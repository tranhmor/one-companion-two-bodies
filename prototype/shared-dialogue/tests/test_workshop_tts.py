"""No paid service calls: all Qwen requests stay on a local HTTP test server."""
import asyncio
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
import wave

from aiohttp import web
from aiohttp.test_utils import TestServer

from woz.providers import ProviderError, ProviderSettings, Providers, qwen_tts_endpoint, realtime_endpoint
from woz.workshop import WorkshopController
from woz.workshop_speech import WorkshopSpeech


def wav_bytes():
    out=io.BytesIO()
    with wave.open(out,"wb") as stream:
        stream.setparams((1,2,24000,0,"NONE","not compressed"))
        stream.writeframes(b"\0\0"*2400)
    return out.getvalue()


class TTSSettingsTests(unittest.TestCase):
    def test_existing_configuration_defaults_to_free_voice_and_preserves_keys(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"private.json"
            path.write_text(json.dumps({"deepseek_key":"private-llm","qwen_key":"private-qwen"}),encoding="utf-8")
            settings=ProviderSettings(path)
            self.assertEqual(settings.load()["tts_engine"],"edge")
            public=settings.save({"tts_engine":"qwen","qwen_tts_voice":"Cherry"})
            self.assertEqual(settings.load()["qwen_key"],"private-qwen")
            self.assertNotIn("private-qwen",json.dumps(public))
            with self.assertRaises(ValueError):settings.save({"tts_engine":"unknown"})

    def test_tts_endpoint_follows_asr_region_and_accepts_explicit_override(self):
        for host in ("dashscope.aliyuncs.com","dashscope-intl.aliyuncs.com","workspace.cn-beijing.maas.aliyuncs.com"):
            cfg={"qwen_url":"https://"+host+"/compatible-mode/v1","qwen_tts_url":""}
            self.assertEqual(qwen_tts_endpoint(cfg),"https://"+host+"/api/v1/services/aigc/multimodal-generation/generation")
        self.assertEqual(qwen_tts_endpoint({"qwen_tts_url":"http://127.0.0.1/custom"}),"http://127.0.0.1/custom")


class RealtimeSettingsTests(unittest.TestCase):
    def test_existing_configuration_without_a_realtime_url_keeps_the_previous_default(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = ProviderSettings(Path(folder) / "private.json")
            with patch.dict("os.environ", {"DASHSCOPE_REALTIME_URL": "", "QWEN_REALTIME_MODEL": ""}):
                cfg = settings.save({"qwen_key": "local-test-key"})
            self.assertEqual(cfg["realtime_model"], "qwen3.8-omni-flash-realtime")
            self.assertEqual(realtime_endpoint(cfg), "wss://dashscope.aliyuncs.com/api-ws/v1/realtime")

    def test_realtime_voice_can_be_cleared_back_to_model_default(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = ProviderSettings(Path(folder) / "private.json")
            with patch.dict("os.environ", {"QWEN_REALTIME_VOICE": ""}):
                settings.save({"qwen_key": "local-test-key", "realtime_voice": "Raymond"})
                self.assertEqual(settings.load()["realtime_voice"], "Raymond")
                settings.save({"realtime_voice": ""})
                self.assertEqual(settings.load()["realtime_voice"], "")
                self.assertEqual(settings.load()["qwen_key"], "local-test-key")

    def test_qwen38_honors_saved_public_and_workspace_endpoints(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = ProviderSettings(Path(folder) / "private.json")
            for host in ("dashscope.aliyuncs.com", "dashscope-intl.aliyuncs.com",
                         "example.cn-beijing.maas.aliyuncs.com"):
                with self.subTest(host=host):
                    endpoint = f"wss://{host}/api-ws/v1/realtime"
                    settings.save({"realtime_model": "qwen3.8-omni-flash-realtime",
                                   "realtime_url": endpoint + "/"})
                    self.assertEqual(realtime_endpoint(settings.load()), endpoint)


class TTSTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.calls=[];self.download_headers=[];self.http_status=200
        self.audio=wav_bytes();self.audio_url=None;self.gate=None;self.entered=asyncio.Event()
        async def synthesize(request):
            self.calls.append({"body":await request.json(),"auth":request.headers.get("Authorization")})
            self.entered.set()
            if self.gate:await self.gate.wait()
            if self.http_status!=200:return web.json_response({"message":"must-not-echo-secret"},status=self.http_status)
            return web.json_response({"request_id":"local-tts-1","usage":{"characters":4},
                "output":{"audio":{"url":self.audio_url or str(self.server.make_url("/voice.wav"))}}})
        async def download(request):
            self.download_headers.append(request.headers.get("Authorization"))
            return web.Response(body=self.audio,content_type="audio/wav")
        app=web.Application();app.router.add_post("/tts",synthesize);app.router.add_get("/voice.wav",download)
        self.server=TestServer(app);await self.server.start_server()
        self.settings=ProviderSettings(Path(self.tmp.name)/"private.json")
        self.settings.save({"qwen_key":"local-test-key","tts_engine":"qwen",
            "qwen_tts_url":str(self.server.make_url("/tts"))})
        self.providers=Providers(self.settings)
        self.speech=WorkshopSpeech(Path(self.tmp.name)/"cache",self.providers)

    async def asyncTearDown(self):
        if self.gate:self.gate.set()
        await self.speech.close();await self.server.close();self.tmp.cleanup()

    async def test_qwen_contract_and_audio_download_never_receive_bearer_together(self):
        result=await self.providers.synthesize("你好，我在听。")
        self.assertEqual(self.calls[0]["body"],{"model":"qwen3-tts-flash","input":{
            "text":"你好，我在听。","voice":"Cherry","language_type":"Auto"}})
        self.assertEqual(self.calls[0]["auth"],"Bearer local-test-key")
        self.assertEqual(self.download_headers,[None])
        self.assertEqual(result["audio"],self.audio)
        self.assertNotIn("url",result)

    async def test_repeated_text_uses_cache_and_normalizes_audio(self):
        first=await self.speech.synthesize("你好，我在听。")
        second=await self.speech.synthesize("你好，我在听。")
        self.assertEqual(first,second);self.assertEqual(len(self.calls),1)
        self.assertTrue(self.speech.last_receipt["cache_hit"])
        with wave.open(str(first),"rb") as clip:
            self.assertEqual((clip.getframerate(),clip.getnchannels(),clip.getsampwidth()),(48000,1,2))

    async def test_cache_separates_voice_and_model_profiles(self):
        first=await self.speech.synthesize("同一文本")
        self.settings.save({"qwen_tts_voice":"Serena"})
        second=await self.speech.synthesize("同一文本")
        self.settings.save({"qwen_tts_model":"test-other-model"})
        third=await self.speech.synthesize("同一文本")
        self.assertEqual(len({first,second,third}),3);self.assertEqual(len(self.calls),3)

    async def test_service_failure_is_sanitized_and_never_falls_back(self):
        self.http_status=403
        self.speech.edge.synthesize=AsyncMock(side_effect=AssertionError("Unexpected voice fallback"))
        with self.assertRaises(ProviderError) as raised:await self.speech.synthesize("测试")
        self.assertNotIn("must-not-echo-secret",str(raised.exception))
        self.assertNotIn("local-test-key",str(raised.exception))
        self.speech.edge.synthesize.assert_not_called()
        self.assertFalse(list(self.speech.root.glob("*.wav")))

    async def test_cancel_during_cloud_request_leaves_no_audio_cache(self):
        self.gate=asyncio.Event()
        task=asyncio.create_task(self.speech.synthesize("尚未完成"))
        await self.entered.wait();task.cancel()
        with self.assertRaises(asyncio.CancelledError):await task
        self.gate.set()
        self.assertFalse(list(self.speech.root.glob("pending-*")))
        self.assertFalse(list(self.speech.root.glob("*.wav")))

    async def test_invalid_audio_does_not_poison_cache(self):
        self.audio=b"not audio"
        with self.assertRaises(Exception):await self.speech.synthesize("失败的音频")
        self.assertFalse(list(self.speech.root.glob("pending-*")))
        self.assertFalse(list(self.speech.root.glob("*.wav")))

    async def test_unexpected_audio_host_is_not_fetched(self):
        self.audio_url="http://192.168.123.161/private"
        with self.assertRaises(ProviderError):await self.providers.synthesize("测试")
        self.assertEqual(self.download_headers,[])

    async def test_model_and_manual_reply_share_voice_and_cached_audio(self):
        self.providers.generate=AsyncMock(return_value={"text":"同一回复","model":"local-test"})
        controller=WorkshopController(Path(self.tmp.name)/"runtime",self.providers,synth=self.speech)
        try:
            await controller.new_session()
            await controller.submit("测试输入");await controller.pending
            first=controller.audio["path"]
            await controller.takeover();await controller.manual_reply("同一回复");await controller.pending
            self.assertEqual(first,controller.audio["path"]);self.assertEqual(len(self.calls),1)
            self.assertEqual(controller.snapshot()["voice_profile"]["id"],"qwen:qwen3-tts-flash:Cherry")
            self.assertTrue(all(e["voice"]=="qwen:qwen3-tts-flash:Cherry" for e in controller.events if e["event"]=="preview_ready"))
        finally:await controller.close()

    async def test_free_mode_never_calls_paid_provider(self):
        self.settings.save({"tts_engine":"edge"})
        free=Path(self.tmp.name)/"free.wav";free.write_bytes(wav_bytes())
        self.speech.edge.synthesize=AsyncMock(return_value=free)
        self.assertEqual(await self.speech.synthesize("批量回归测试"),free)
        self.assertEqual(self.calls,[]);self.assertEqual(self.speech.profile()["label"],"晓晓")
