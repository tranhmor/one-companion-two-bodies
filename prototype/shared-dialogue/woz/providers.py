"""DeepSeek dialogue and Qwen ASR/TTS over the existing aiohttp dependency."""
import asyncio
import base64
import io
import json
import os
from pathlib import Path
import wave
from urllib.parse import urlparse

import aiohttp

DEFAULTS = {
    "deepseek_url": "https://api.deepseek.com",
    "deepseek_model": "deepseek-flash",
    "qwen_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "qwen_model": "qwen3-asr-flash",
    "tts_engine": "edge",
    "qwen_tts_url": "",
    "qwen_tts_model": "qwen3-tts-flash",
    "qwen_tts_voice": "Cherry",
    "realtime_url": "wss://dashscope.aliyuncs.com/api-ws/v1/realtime",
    "realtime_model": "qwen3.8-omni-flash-realtime",
    "realtime_voice": "",
}
ENV = {"deepseek_key": "DEEPSEEK_API_KEY", "deepseek_url": "DEEPSEEK_BASE_URL",
       "deepseek_model": "DEEPSEEK_MODEL", "qwen_key": "DASHSCOPE_API_KEY",
       "qwen_url": "DASHSCOPE_BASE_URL", "qwen_model": "QWEN_ASR_MODEL",
       "tts_engine": "WOZ_TTS_ENGINE", "qwen_tts_url": "QWEN_TTS_URL",
       "qwen_tts_model": "QWEN_TTS_MODEL", "qwen_tts_voice": "QWEN_TTS_VOICE",
       "realtime_url": "DASHSCOPE_REALTIME_URL", "realtime_model": "QWEN_REALTIME_MODEL",
       "realtime_voice": "QWEN_REALTIME_VOICE"}


class ProviderError(RuntimeError):
    pass


def _validate_realtime_url(url):
    parsed = urlparse(url)
    local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    if (not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment
            or not (parsed.scheme == "wss" or (local and parsed.scheme == "ws"))):
        raise ValueError("实时通话地址须为 wss://，且不含凭证或查询参数")


def realtime_endpoint(cfg):
    url = cfg["realtime_url"].strip().rstrip("/")
    _validate_realtime_url(url)
    return url


class ProviderSettings:
    def __init__(self, path):
        self.path = Path(path)

    def load(self):
        saved = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        return {name: saved.get(name) or os.environ.get(env) or DEFAULTS.get(name, "")
                for name, env in ENV.items()}

    def public(self):
        cfg = self.load()
        return {**{k: v for k, v in cfg.items() if not k.endswith("_key")},
                "deepseek_configured": bool(cfg["deepseek_key"]),
                "qwen_configured": bool(cfg["qwen_key"])}

    def save(self, values):
        if not isinstance(values, dict) or set(values) - set(ENV):
            raise ValueError("模型配置字段无效")
        cfg = self.load()
        for key, value in values.items():
            if not isinstance(value, str) or len(value) > 2048:
                raise ValueError("模型配置无效")
            if value.strip():
                cfg[key] = value.strip()
            elif key in {"realtime_voice", "qwen_tts_url"}:
                cfg[key] = ""
        if cfg["tts_engine"] not in {"edge", "qwen"}:
            raise ValueError("请选择晓晓或千问语音")
        for name in ("qwen_tts_model", "qwen_tts_voice", "realtime_model", "realtime_voice"):
            if len(cfg[name]) > 100:
                raise ValueError("语音模型或音色名称过长")
        if cfg["realtime_url"]:
            _validate_realtime_url(cfg["realtime_url"])
            cfg["realtime_url"] = cfg["realtime_url"].rstrip("/")
        for name in ("deepseek_url", "qwen_url", "qwen_tts_url"):
            if name == "qwen_tts_url" and not cfg[name]:
                continue
            parsed = urlparse(cfg[name])
            local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
            if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
                raise ValueError("请填写不含凭证或查询参数的 API 地址")
            if parsed.scheme != "https" and not (local and parsed.scheme == "http"):
                raise ValueError("外部 API 地址须使用 HTTPS")
            cfg[name] = cfg[name].rstrip("/")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        pending = self.path.with_suffix(".pending")
        pending.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        if os.name != "nt":
            pending.chmod(0o600)
        pending.replace(self.path)
        return self.public()


def asr_wav(data):
    """Bound decoding and normalize browser recordings to 16 kHz mono WAV."""
    if not data or len(data) > 4 * 1024 * 1024:
        raise ValueError("录音须非空且不超过 4 MB")
    import av
    pcm = bytearray()
    resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
    try:
        with av.open(io.BytesIO(data)) as source:
            for frame in source.decode(audio=0):
                for output in resampler.resample(frame):
                    pcm.extend(bytes(output.planes[0])[:output.samples * 2])
                if len(pcm) > 16000 * 2 * 30:
                    raise ValueError("每次录音最多 30 秒")
            for output in resampler.resample(None):
                pcm.extend(bytes(output.planes[0])[:output.samples * 2])
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("录音无法解码，请重新录音") from exc
    if not pcm or len(pcm) > 16000 * 2 * 30:
        raise ValueError("录音为空或超过 30 秒")
    result = io.BytesIO()
    with wave.open(result, "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        out.writeframes(pcm)
    return result.getvalue()


def qwen_tts_endpoint(cfg):
    if cfg["qwen_tts_url"]:
        return cfg["qwen_tts_url"]
    base = urlparse(cfg["qwen_url"])
    return base._replace(path="/api/v1/services/aigc/multimodal-generation/generation",
                         params="", query="", fragment="").geturl()


class Providers:
    def __init__(self, settings):
        self.settings = settings

    async def _post(self, base, key, payload):
        endpoint = base.rstrip("/")
        if not endpoint.endswith("/chat/completions"):
            endpoint += "/chat/completions"
        try:
            async with aiohttp.ClientSession(
                    timeout=aiohttp.ClientTimeout(total=40, connect=8), trust_env=True) as client:
                async with client.post(endpoint, json=payload,
                        headers={"Authorization": "Bearer " + key},
                        allow_redirects=False) as response:
                    if response.status != 200:
                        labels = {401: "密钥无效或 API 地址／地域不匹配", 403: "当前密钥无权调用此模型",
                                  429: "调用频率或额度受限"}
                        raise ProviderError(labels.get(response.status, "模型服务返回错误") +
                                            "（HTTP " + str(response.status) + "）")
                    raw = bytearray()
                    async for chunk in response.content.iter_chunked(65536):
                        raw.extend(chunk)
                        if len(raw) > 1024 * 1024:
                            raise ProviderError("模型响应过大")
                    result = json.loads(raw)
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise ProviderError("模型连接失败或超时，请检查网络及 API 地址") from exc
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ProviderError("模型返回了无效数据") from exc
        try:
            choice = result["choices"][0]
            if choice.get("finish_reason") == "length":
                raise ProviderError("模型回复被截断，请重试")
            content = choice["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                raise ProviderError("模型未返回可用文字")
            return content.strip(), result.get("id", "")
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError("模型响应格式不符合接口约定") from exc

    async def generate(self, messages):
        cfg = self.settings.load()
        if not cfg["deepseek_key"]:
            raise ProviderError("请先在本机配置 DeepSeek API Key")
        text, request = await self._post(cfg["deepseek_url"], cfg["deepseek_key"], {
            "model": cfg["deepseek_model"], "messages": messages, "stream": False,
            "max_tokens": 256, "thinking": {"type": "disabled"}})
        if len(text) > 500:
            raise ProviderError("回复超过语音长度上限，请重试")
        return {"text": text, "provider_request_id": request, "model": cfg["deepseek_model"]}

    async def studio_json(self, system, user, max_tokens=400):
        """One JSON-only request for the 编排设计 tools (describe → keyframes, open questions)."""
        cfg = self.settings.load()
        if not cfg["deepseek_key"]:
            raise ProviderError("请先在本机配置 DeepSeek API Key")
        raw, request = await self._post(cfg["deepseek_url"], cfg["deepseek_key"], {
            "model": cfg["deepseek_model"], "stream": False, "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "thinking": {"type": "disabled"}, "response_format": {"type": "json_object"}})
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            raise ProviderError("模型返回格式无效，请重试") from None
        if not isinstance(data, dict):
            raise ProviderError("模型返回格式无效，请重试")
        return data, request, cfg["deepseek_model"]

    async def generate_with_motion(self, messages, actions, history=None):
        """One model request decides both spoken text and a constrained gesture."""
        cfg=self.settings.load()
        if not cfg['deepseek_key']:
            raise ProviderError('请先在本机配置 DeepSeek API Key')
        instruction=(
            '为当前身体共同决定自然语言回复与非语言动作。输出一个 json 对象，且仅包含 '
            'text、action、intent 三个字段。text 是自然、简短的口语回复，跟随用户使用的语言（不限定语言），通常一至两句；'
            'action 是下方动作 id 之一，或者 null；intent 是不超过40字的简短表达意图标签。'
            '根据整个对话自主选择合适动作，不要求用户先报动作名；不需要每句话都做动作。'
            '用户要求停止、暂停、安静、不动或不要动作时，action 必须为 null。'
            '不能生成列表外的动作、参数、代码、身体切换或运动次数。动作只执行一次。'
            '动作会与语音同时尝试播放，但仍需本机许可和连接；不要声称动作已经做完。'
            '跨身体延续交流风格与回应意图，适应当前身体；不强行用不合适动作替代缺失动作。'
            '不要对用户用生气或委屈施压；这类动作仅用于用户明确邀请的表演。'
            '可用动作：'+json.dumps(actions,ensure_ascii=False)+
            '。最近的动作规划记录（不等于现场动作已经完成）：'+json.dumps(history or [],ensure_ascii=False)+
            '。json 示例：{"text":"好呀，我们慢慢聊。","action":null,"intent":"倾听"}。')
        prompt=[dict(message) for message in messages]
        prompt[0]={**prompt[0],'content':prompt[0]['content']+'\n'+instruction}
        raw,request=await self._post(cfg['deepseek_url'],cfg['deepseek_key'],{
            'model':cfg['deepseek_model'],'messages':prompt,'stream':False,
            'max_tokens':512,'thinking':{'type':'disabled'},'response_format':{'type':'json_object'}})
        try:
            result=json.loads(raw)
            if not isinstance(result,dict) or set(result)!={'text','action','intent'}:
                raise ValueError()
            text,action,intent=result['text'],result['action'],result['intent']
            if not isinstance(text,str) or not text.strip() or len(text)>500:
                raise ValueError()
            if action is not None and (not isinstance(action,str) or action not in {item['id'] for item in actions}):
                raise ValueError()
            if not isinstance(intent,str) or len(intent)>40:
                raise ValueError()
        except (ValueError,TypeError,KeyError):
            raise ProviderError('模型动作规划格式无效，本次不执行动作，请重试') from None
        return {'text':text.strip(),'action':action,'intent':intent,
                'provider_request_id':request,'model':cfg['deepseek_model']}

    async def choose_call_action(self, messages, body, actions):
        """Validate a single OM1 action alongside the realtime speech channel."""
        try:
            from ._om1_output import CortexOutputModel
        except ModuleNotFoundError as exc:
            raise ProviderError('动作决策需要 Pydantic，请安装工作台依赖') from exc
        cfg = self.settings.load()
        if not cfg['deepseek_key']:
            raise ProviderError('请先配置 DeepSeek 动作决策密钥')
        prompt = {
            'role': 'system',
            'content': (
                f'当前身体是 {body}。语音伙伴正在自行回复。结合对话语义选择自然的伴随动作。'
                '只返回 JSON 对象 {"actions":[]} 或 {"actions":[{"type":"gesture","value":"动作ID"}]}。'
                '至多一个动作。用户要求安静、停止或不动时返回空数组。无需每轮做动作。'
                '生气和委屈只用于明确邀请的表演。动作目录：' + json.dumps(actions, ensure_ascii=False)
            ),
        }
        raw, _ = await self._post(cfg['deepseek_url'], cfg['deepseek_key'], {
            'model': cfg['deepseek_model'], 'messages': [prompt, *messages],
            'response_format': {'type': 'json_object'}, 'stream': False,
            'thinking': {'type': 'disabled'}, 'max_tokens': 100,
        })
        try:
            data = json.loads(raw)
            # The teammate's prompt used "name"; keep accepting its earlier responses.
            if isinstance(data, dict) and isinstance(data.get('actions'), list):
                for call in data['actions']:
                    if isinstance(call, dict) and 'type' not in call and 'name' in call:
                        call['type'] = call.pop('name')
            calls = CortexOutputModel.model_validate(data, strict=True).actions
        except (ValueError, KeyError, TypeError) as exc:
            raise ProviderError('动作模型返回了无效的动作格式') from exc
        if calls == []:
            return None
        if len(calls) == 1 and calls[0].type == 'gesture':
            if calls[0].value in {action['id'] for action in actions}:
                return calls[0].value
        raise ProviderError('动作决策超出当前目录')

    async def transcribe(self, audio):
        cfg = self.settings.load()
        if not cfg["qwen_key"]:
            raise ProviderError("请先在本机配置千问／百炼 API Key")
        text, request = await self._post(cfg["qwen_url"], cfg["qwen_key"], {
            "model": cfg["qwen_model"], "messages": [{"role": "user", "content": [{
                "type": "input_audio", "input_audio": {
                    "data": "data:audio/wav;base64," + base64.b64encode(audio).decode("ascii")}}]}],
            "stream": False, "asr_options": {"enable_itn": True}})
        if len(text) > 2000:
            raise ProviderError("识别文字过长，请分段说话")
        return {"text": text, "provider_request_id": request, "model": cfg["qwen_model"]}

    async def synthesize(self, text, cfg=None):
        cfg = cfg or self.settings.load()
        if not cfg["qwen_key"]:
            raise ProviderError("请先在本机配置千问／百炼 API Key")
        if not isinstance(text, str) or not text.strip() or len(text) > 500:
            raise ValueError("语音文字须为 1–500 个字符")
        endpoint = qwen_tts_endpoint(cfg)
        payload = {"model": cfg["qwen_tts_model"], "input": {
            "text": text, "voice": cfg["qwen_tts_voice"], "language_type": "Auto"}}
        try:
            async with aiohttp.ClientSession(
                    timeout=aiohttp.ClientTimeout(total=45, connect=8), trust_env=True) as client:
                async with client.post(endpoint, json=payload,
                        headers={"Authorization": "Bearer " + cfg["qwen_key"]},
                        allow_redirects=False) as response:
                    if response.status != 200:
                        labels = {400: "请检查千问语音模型与音色", 401: "密钥无效或地域不匹配",
                                  403: "当前密钥无权调用千问语音", 429: "调用频率或额度受限"}
                        raise ProviderError(labels.get(response.status, "千问语音服务返回错误") +
                                            "（HTTP " + str(response.status) + "）")
                    raw = bytearray()
                    async for chunk in response.content.iter_chunked(65536):
                        raw.extend(chunk)
                        if len(raw) > 1024 * 1024:
                            raise ProviderError("千问语音响应过大")
                    result = json.loads(raw)
                try:
                    url = result["output"]["audio"]["url"]
                    parsed = urlparse(url)
                    local_api = urlparse(endpoint).hostname in {"localhost", "127.0.0.1", "::1"}
                    local_audio = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
                    official = bool(parsed.hostname and parsed.hostname.endswith(".aliyuncs.com"))
                    if (parsed.username or parsed.password or parsed.fragment or
                            parsed.scheme not in {"http", "https"} or
                            not (official or local_api and local_audio)):
                        raise ValueError("Unexpected audio host")
                    if official:
                        url = parsed._replace(scheme="https").geturl()
                except (KeyError, TypeError, ValueError, AttributeError) as exc:
                    raise ProviderError("千问未返回有效的音频地址") from exc
                # No bearer header on the signed audio URL, and no redirects.
                async with client.get(url, allow_redirects=False) as response:
                    if response.status != 200:
                        raise ProviderError("千问音频下载失败（HTTP " + str(response.status) + "）")
                    audio = bytearray()
                    async for chunk in response.content.iter_chunked(65536):
                        audio.extend(chunk)
                        if len(audio) > 16 * 1024 * 1024:
                            raise ProviderError("千问音频超过大小限制")
                    if not audio:
                        raise ProviderError("千问返回了空音频")
                usage = result.get("usage") or {}
                return {"audio": bytes(audio), "provider_request_id": result.get("request_id", ""),
                        "model": cfg["qwen_tts_model"], "characters": usage.get("characters")}
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise ProviderError("千问语音连接失败或超时，请检查网络及地域配置") from exc
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ProviderError("千问语音返回了无效数据") from exc
