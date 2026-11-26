"""Realtime call: browser mic → this Mac → Qwen-Omni-Realtime → the current body's speaker.

The cloud connection (and the API key) stays in this process. Replies stream into the
same body outputs as recorded speech, and every utterance is written to the shared
memory so the push-to-talk mode, WoZ and the transcript see one conversation.
"""
import asyncio
import base64
import contextlib
import json
import math
import time
import uuid
from array import array
from urllib.parse import quote

import aiohttp

from .providers import realtime_endpoint
from .om1_call import (CallActionAgent, MINI_GESTURE_TOOL, STUDIO_EXPRESSION_TOOL,
                       mini_gesture_tool, studio_expression_tool)
from .stream_source import StreamablePCM

IN_RATE = 16000          # browser mic, PCM16 mono
OUT_RATE = 24000         # cloud reply audio, PCM16 mono
APPEND_BYTES = IN_RATE * 2 // 10   # forward mic audio in 100 ms pieces
ECHO_TAIL_S = 0.35       # keep the mic gated briefly after the body stops talking
HISTORY_CHARS = 2000
LEVEL_WINDOW = OUT_RATE * 40 // 1000   # one waveform level per 40 ms of reply audio
HANDSHAKE_TIMEOUT = 15
REALTIME_HINT = ("这是实时语音通话：说口语，一次一到两句；用户可能随时插话，"
                 "被打断时不要重复刚才说过的话，直接回应新的内容。")
PHASES = {"off", "connecting", "listening", "user_speaking", "thinking", "speaking"}
VAD_TYPES = {"semantic_vad", "server_vad"}
DEFAULT_VAD_TYPE = "semantic_vad"
DEFAULT_VAD_THRESHOLD = 0.7
DEFAULT_NOISE_GATE = 20
GATE_MAX_RMS = 0.06
GATE_HOLD_CHUNKS = 3


class RealtimeError(RuntimeError):
    pass


def default_voice(model):
    """The server's own fallback ('Chelsie') is rejected by newer models, so always name one."""
    name = (model or "").lower()
    return "Tina" if name.startswith(("qwen3.8", "qwen3.5")) else "Cherry"


def supports_semantic_vad(model):
    return (model or "").lower().startswith(("qwen3.8", "qwen3.5"))


def supports_mini_gesture_tool(model):
    return model.lower().startswith(("qwen3.8-omni-flash-realtime", "qwen3.5-omni-flash-realtime",
                                     "qwen3.5-omni-plus-realtime"))


def explain(message):
    text = str(message)
    if "Voice" in text and "not supported" in text:
        return "这个实时模型不支持所选音色，请在“模型”页改成它支持的音色（例如 Tina）。原文：" + text[:160]
    if "semantic_vad" in text or "turn_detection" in text:
        return "当前实时模型不支持所选检测方式，请将“检测方式”切回纯声学（server_vad）。原文：" + text[:160]
    if "Arrearage" in text or "overdue" in text.lower():
        return "百炼账户欠费或额度不足，请到百炼控制台查看。原文：" + text[:160]
    if "Model.AccessDenied" in text or "AccessDenied" in text:
        return "这个 Key 无权使用该实时模型，请在百炼控制台开通。原文：" + text[:160]
    return text[:300]


def upsample(pcm, last=0):
    """24 kHz → 48 kHz PCM16 by linear interpolation; returns (bytes, last sample)."""
    src = array("h")
    src.frombytes(pcm[:len(pcm) // 2 * 2])
    out = array("h", bytes(len(src) * 4))
    prev = last
    for i, sample in enumerate(src):
        out[2 * i] = (prev + sample) // 2
        out[2 * i + 1] = sample
        prev = sample
    return out.tobytes(), prev


def pcm_rms(pcm):
    samples = array("h")
    samples.frombytes(pcm[:len(pcm) // 2 * 2])
    if not samples:
        return 0.0
    return math.sqrt(sum(v * v for v in samples) / len(samples)) / 32768


def levels(pcm):
    samples = array("h")
    samples.frombytes(pcm[:len(pcm) // 2 * 2])
    result = []
    for start in range(0, len(samples), LEVEL_WINDOW):
        chunk = samples[start:start + LEVEL_WINDOW]
        if chunk:
            rms = math.sqrt(sum(v * v for v in chunk) / len(chunk)) / 32768
            result.append(round(min(1.0, rms * 4), 3))
    return result


class RealtimeClient:
    """Thin WebSocket client for the DashScope realtime protocol."""

    def __init__(self, url, model, key, on_event):
        self.url, self.model, self.key, self.on_event = url, model, key, on_event
        self.http = self.ws = self.reader = None
        self.lock = asyncio.Lock()

    async def connect(self):
        self.http = aiohttp.ClientSession(trust_env=True, timeout=aiohttp.ClientTimeout(total=None, connect=10))
        try:
            self.ws = await self.http.ws_connect(
                self.url + "?model=" + quote(self.model, safe=""), heartbeat=20,
                headers={"Authorization": "Bearer " + self.key}, max_msg_size=16 * 1024 * 1024,
                timeout=aiohttp.ClientWSTimeout(ws_close=2))
        except aiohttp.WSServerHandshakeError as exc:
            await self.http.close()
            labels = {401: "百炼 Key 无效，或 Key 与地址的地域不匹配", 403: "这个 Key 无权使用该实时模型",
                      404: "实时通话地址或模型名不正确", 429: "调用频率或额度受限"}
            raise RealtimeError(labels.get(exc.status, "实时通话服务拒绝连接") + "（HTTP " + str(exc.status) + "）") from None
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
            await self.http.close()
            raise RealtimeError("实时通话连接失败，请检查网络和实时通话地址") from exc
        self.reader = asyncio.create_task(self._read())

    async def send(self, event):
        event.setdefault("event_id", "evt_" + uuid.uuid4().hex[:20])
        async with self.lock:
            if self.ws is None or self.ws.closed:
                raise RealtimeError("实时通话连接已断开")
            await self.ws.send_str(json.dumps(event, ensure_ascii=False))

    async def _read(self):
        try:
            async for message in self.ws:
                if message.type == aiohttp.WSMsgType.TEXT:
                    try:
                        event = json.loads(message.data)
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        continue
                    if isinstance(event, dict):
                        await self.on_event(event)
                elif message.type in {aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED}:
                    break
        finally:
            with contextlib.suppress(Exception):
                await self.on_event({"type": "_closed"})

    async def close(self):
        reader = self.reader if self.reader is not asyncio.current_task() else None
        try:
            if self.ws is not None and not self.ws.closed:
                with contextlib.suppress(Exception):
                    await self.ws.close()
        finally:
            if reader:
                reader.cancel()
            if self.http is not None:
                await self.http.close()
            if reader:
                await asyncio.gather(reader, return_exceptions=True)


class LiveCall:
    """One realtime call at a time, bound to the controller's current body."""

    def __init__(self, controller, settings, motion=None, client_factory=RealtimeClient,
                 speaker_factory=None, studio=None):
        self.controller, self.settings, self.motion, self.studio = controller, settings, motion, studio
        self.client_factory, self.speaker_factory = client_factory, speaker_factory
        self.client = None
        self.active, self.ready, self.phase = False, False, "off"
        self.closing = self.suspended = False
        self.cfg = self.endpoint = None
        self.session_created = self.session_updated = None
        self.handshake_error = None
        self.body = None
        self.barge, self.silence_ms, self.motion_preset = False, 600, None
        self.vad_type, self.vad_threshold, self.noise_gate = DEFAULT_VAD_TYPE, DEFAULT_VAD_THRESHOLD, DEFAULT_NOISE_GATE
        self.gate_hold = 0
        self.motion_context_only = False
        self.action_agent = CallActionAgent(self)
        self.mini_gesture_tool_enabled = False
        self.mini_tool_ids = ()
        self.studio_tool_enabled = False
        self.studio_tool_signature = None
        self.gesture_followup_item = None
        self.notify = None
        self.source = self.guard = self.adapter = self.owned_speaker = None
        self.mic = bytearray()
        self.last_sample = 0
        self.response = None
        self.playback = None
        self.user_partial = self.agent_partial = ""
        self.speech_item = self.reply_item = None
        self.last_spoken_item = None
        self.pending_transcripts = {}
        self.speaking_until = 0.0
        self.user_stopped_at = None
        self.started_at = None
        self.monitor = None
        self.motion_launch = self.motion_task = None
        self.motion_notice = None
        self.memory_mark = None
        self.stats = {"turns": 0, "barge_ins": 0, "dropped_mic_ms": 0, "gated_mic_ms": 0}
        self.error = None
        self.last_error = None

    # ---------- public state ----------
    def snapshot(self):
        return {"active": self.active, "phase": self.phase, "body": self.body, "barge": self.barge,
                "silence_ms": self.silence_ms, "vad_type": self.vad_type,
                "vad_threshold": self.vad_threshold, "noise_gate": self.noise_gate,
                "user_partial": self.user_partial, "agent_partial": self.agent_partial, "error": self.error,
                "seconds": round(time.monotonic() - self.started_at) if self.active and self.started_at else 0}

    async def _tell(self, message):
        if self.notify:
            with contextlib.suppress(Exception):
                await self.notify(message)

    async def _set_phase(self, phase):
        if phase != self.phase:
            self.phase = phase
            await self._tell({"type": "status", **self.snapshot()})

    # ---------- start / stop ----------
    async def start(self, options=None):
        if self.active or self.closing:
            raise ValueError("已经在通话中")
        c = self.controller
        c._allowed()
        if c.mode != "model_auto":
            raise ValueError("WoZ 接管中，请先恢复模型模式再开始通话")
        if c.state != "ready" or (c.pending and not c.pending.done()):
            raise ValueError("请先等待当前对话结束，再开始实时通话")
        if self.motion and self.motion.kind == "sequence" and self.motion.task and not self.motion.task.done():
            raise ValueError("请先等待当前编排结束，再开始实时通话")
        cfg = self.settings.load()
        if not cfg.get("qwen_key"):
            raise ValueError("请先在“模型”页填写百炼 API Key")
        endpoint = realtime_endpoint(cfg)
        options = options or {}
        self.motion_context_only = options.get("motion_context_only") is True
        self.motion_preset = None
        self._apply(options)
        self.cfg, self.endpoint = cfg, endpoint
        self.voice = cfg.get("realtime_voice") or default_voice(cfg["realtime_model"])
        self.error, self.last_error, self.body = None, None, c.body
        self.motion_notice = None
        self.gate_hold = 0
        self.stats = {"turns": 0, "barge_ins": 0, "dropped_mic_ms": 0, "gated_mic_ms": 0}
        self.suspended = False
        self.speaking_until = 0.0
        self.active, self.ready, self.phase = True, False, "connecting"
        try:
            await self._tell({"type": "status", **self.snapshot()})
            await self._bind_output(self.body)
            await self._open_cloud()
            self.started_at = time.monotonic()
            self.action_agent.note_activity(user_spoke=True)
            self.monitor = asyncio.create_task(self._watch())
            c.emit("realtime_call_started", model=cfg["realtime_model"], voice=self.voice,
                   silence_ms=self.silence_ms, barge=self.barge, vad_type=self._effective_vad_type(),
                   vad_threshold=self.vad_threshold, noise_gate=self.noise_gate, simulation=c.simulation(self.body),
                   **c.expression_ref(self.body))
            await self._set_phase("listening")
        except asyncio.CancelledError:
            await self.end("start_cancelled")
            raise
        except Exception as exc:
            message = str(exc) if isinstance(exc, (ValueError, RealtimeError)) else "实时通话启动失败"
            await self.end("start_failed", message)
            raise ValueError(message) from None

    async def _open_cloud(self, handoff=False):
        self.session_created, self.session_updated = asyncio.Event(), asyncio.Event()
        self.handshake_error = None
        cfg = self.cfg
        self.studio_tool_enabled = bool(
            self.motion_context_only and self.studio is not None
            and self.studio.agent_mode
            and supports_mini_gesture_tool(cfg["realtime_model"])
        )
        self.mini_gesture_tool_enabled = bool(
            not self.studio_tool_enabled
            and self.motion_context_only and self.motion and self.body == "reachy"
            and getattr(self.motion, "agent_allowed", True)
            and supports_mini_gesture_tool(cfg["realtime_model"])
        )

        async def on_event(event):
            if self.client is client:
                await self._on_event(event)

        client = self.client_factory(self.endpoint, cfg["realtime_model"], cfg["qwen_key"], on_event)
        self.client = client

        async def configure():
            await client.connect()
            await self.session_created.wait()
            if self.handshake_error:
                raise RealtimeError(self.handshake_error)
            session = {"modalities": ["text", "audio"], "instructions": self._instructions(handoff),
                       "input_audio_format": "pcm", "output_audio_format": "pcm",
                       "input_audio_transcription": {"model": "qwen3-asr-flash-realtime"},
                       "voice": self.voice, "turn_detection": self._turn_detection()}
            if self.studio_tool_enabled:
                repertoire = self.studio.agent_catalog(self.body)
                eligible = repertoire["eligible"]
                session["tools"] = [studio_expression_tool(eligible)] if eligible else []
                self.studio_tool_signature = self._studio_signature(repertoire)
            elif self.mini_gesture_tool_enabled:
                catalog = self.action_agent.catalog("reachy")
                session["tools"] = [mini_gesture_tool(catalog)] if catalog else []
                self.mini_tool_ids = tuple(g["id"] for g in catalog)
                self.studio_tool_signature = None
            else:
                self.studio_tool_signature = self._studio_signature()
            await client.send({"type": "session.update", "session": session})
            await self.session_updated.wait()
            if self.handshake_error:
                raise RealtimeError(self.handshake_error)

        try:
            await asyncio.wait_for(configure(), HANDSHAKE_TIMEOUT)
        except asyncio.TimeoutError:
            raise RealtimeError("等待实时通话服务确认配置超时") from None
        if not self.active or self.client is not client:
            raise RealtimeError("实时通话已取消")
        self.ready = True
        self._mark_memory()

    async def _close_cloud(self):
        client, self.client = self.client, None
        if client:
            await client.close()

    async def end(self, reason="operator", message=None):
        self.action_agent.revoke()
        if not self.active:
            return
        self.active, self.ready, self.closing = False, False, True
        self.error = message
        try:
            await self._cancel_linked_motion()
            if self.monitor and self.monitor is not asyncio.current_task():
                self.monitor.cancel()
                await asyncio.gather(self.monitor, return_exceptions=True)
            self.monitor = None
            with contextlib.suppress(RuntimeError):
                self._settle_output("call_ended")
            if self.adapter and self.adapter is not self.owned_speaker:
                try:
                    await self.adapter.stop()
                except Exception:
                    message = message or "通话已结束，但声音输出未确认停止，请现场检查"
                    self.error = message
            await self._close_cloud()
            if self.owned_speaker:
                with contextlib.suppress(Exception):
                    await self.owned_speaker.close()
            self.owned_speaker = self.adapter = self.source = self.guard = None
            self.cfg = self.endpoint = None
            seconds = round(time.monotonic() - self.started_at, 1) if self.started_at else 0
            self.started_at = None
            self.phase = "off"
            with contextlib.suppress(RuntimeError):
                self.controller.emit("realtime_call_ended", reason=reason, seconds=seconds, **self.stats)
            await self._tell({"type": "ended", "reason": reason, "message": message, **self.snapshot()})
        finally:
            self.closing = False

    # ---------- options ----------
    def _apply(self, options):
        if "barge" in options:
            self.barge = options["barge"] is True
        if "silence_ms" in options:
            value = options["silence_ms"]
            if type(value) is not int or not 200 <= value <= 3000:
                raise ValueError("断句停顿须在 200–3000 毫秒之间")
            self.silence_ms = value
        if "vad_type" in options:
            value = options["vad_type"]
            if value not in VAD_TYPES:
                raise ValueError("检测方式须为 semantic_vad 或 server_vad")
            self.vad_type = value
        if "vad_threshold" in options:
            value = options["vad_threshold"]
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value) or not 0.0 <= float(value) <= 1.0):
                raise ValueError("抗噪阈值须在 0.0–1.0 之间")
            self.vad_threshold = round(float(value), 2)
        if "noise_gate" in options:
            value = options["noise_gate"]
            if type(value) is not int or not 0 <= value <= 100:
                raise ValueError("本地降噪门限须在 0–100 之间")
            self.noise_gate = value
            if value == 0:
                self.gate_hold = 0
        if "motion_preset" in options and not self.motion_context_only:
            preset = options["motion_preset"]
            if preset is not None and not isinstance(preset, str):
                raise ValueError("联动动作无效")
            if (preset or None) != self.motion_preset:
                self.motion_notice = None
            self.motion_preset = preset or None

    def _effective_vad_type(self):
        model = (self.cfg or {}).get("realtime_model", "")
        if self.vad_type == "semantic_vad" and not supports_semantic_vad(model):
            return "server_vad"
        return self.vad_type

    def _turn_detection(self):
        return {"type": self._effective_vad_type(), "threshold": self.vad_threshold,
                "silence_duration_ms": self.silence_ms}

    async def set_options(self, options):
        before = (self.silence_ms, self.vad_type, self.vad_threshold)
        self._apply(options)
        if self._stream_allowed() and (self.silence_ms, self.vad_type, self.vad_threshold) != before:
            await self.client.send({"type": "session.update", "session": {"turn_detection": self._turn_detection()}})
        await self._tell({"type": "status", **self.snapshot()})

    # ---------- output binding ----------
    async def _bind_output(self, body):
        c = self.controller
        if c.simulation(body):
            if self.owned_speaker is None:
                if self.speaker_factory:
                    self.owned_speaker = await self.speaker_factory()
                else:
                    from .local_speaker import LocalSpeakerAudio, default_speaker_name
                    speaker = LocalSpeakerAudio(lambda *a, **k: None)
                    self.owned_speaker = speaker
                    import sounddevice
                    await speaker.connect({"speaker": default_speaker_name(sounddevice)})
            adapter = self.owned_speaker
        else:
            adapter = getattr(c.bodies, "adapters", {}).get(body)
            if adapter is None or not adapter.ready():
                raise ValueError("当前身体的声音输出未连接")
        source = getattr(adapter, "source", None)
        if source is None and hasattr(adapter, "sources"):
            source = adapter.sources.get("dog")
        if not isinstance(source, StreamablePCM):
            raise ValueError("实时通话需要可连续播放的输出：Reachy 请选“指定 Reachy USB 声卡”")
        self.adapter = adapter
        self.source, self.guard = source, getattr(adapter, "guard", None)

    def _locked(self):
        return self.guard if self.guard is not None else contextlib.nullcontext()

    def _stop_audio(self, reason):
        playback, self.playback = self.playback, None
        if self.source is not None:
            with self._locked():
                if self.source.streaming:
                    if playback:
                        delivery = "interrupted" if self.source.started else "cancelled"
                        self._set_delivery(playback, delivery)
                    self.source.stop(reason)
                elif playback:
                    self._set_delivery(playback, "source_completed")
        self.speaking_until = time.monotonic() + ECHO_TAIL_S

    @staticmethod
    def _set_delivery(response, delivery):
        response["delivery"] = delivery
        if response.get("turn"):
            response["turn"].delivery = delivery

    def _source_busy(self):
        return bool(self.source is not None and self.source.streaming)

    def speaking(self):
        return self._source_busy() or time.monotonic() < self.speaking_until or bool(
            self.response and self.response["audio"] and not self.response["barged"])

    def _stream_allowed(self):
        c = self.controller
        return (self.active and self.ready and not self.suspended and self.phase != "connecting"
                and c.body == self.body and c.state == "ready" and c.mode == "model_auto")

    # ---------- instructions from the shared memory ----------
    def _instructions(self, handoff):
        memory = self.controller.memory
        lines = []
        for turn in memory.turns:
            if turn.deleted or not turn.context_valid:
                continue
            if turn.role == "assistant" and turn.delivery in {"pending", "ready", "cancelled", "failed"}:
                continue
            who = "用户" if turn.role == "user" else "伙伴（" + ("Go2" if turn.body == "go2" else "Mini") + "）"
            text = turn.text
            if turn.role == "assistant" and turn.delivery not in {"preview_completed", "operator_confirmed"}:
                text += "（这条回复未确认完整播放，用户可能只听到一部分。）"
            lines.append(who + "：" + text)
        history = "\n".join(lines)
        if len(history) > HISTORY_CHARS:
            history = history[-HISTORY_CHARS:]
            history = history[history.find("\n") + 1:] if "\n" in history else history
        body = self.body or self.controller.body or "reachy"
        gestures = self.action_agent.catalog(body)
        names = "、".join(gesture["name"] for gesture in gestures) or "暂无启用动作"
        body_name = "Go2" if body == "go2" else "Reachy Mini"
        ctx = self.controller.expression_context(body)
        text = memory.system_prompt(body_name, handoff, ctx["tone"],
                                    intent=ctx["intent"], notes=ctx["notes"]) + "\n" + REALTIME_HINT
        text += (f"\n动作能力（{body_name}）：{names}。这些预设用于理解当前身体的能力。"
                 "实际动作由工作台和现场许可决定。回复时用自然口语，避免输出动作指令或说动作已经发生。")
        if self.studio_tool_enabled and self.studio is not None:
            eligible = self.studio.agent_catalog(body)["eligible"]
            moment_tag = {"reply": "对话回应", "listening": "倾听反馈", "thinking": "思考等待", "idle": "安静陪伴"}
            if eligible:
                listing = "；".join(
                    f"「{e['name']}」[{moment_tag.get(e.get('moment', 'reply'), '对话回应')}]（触发：{e['intent']}"
                    + (f"；语气：{e['tone']}" if e.get("tone") else "") + "）"
                    for e in eligible
                )
                text += (f"\n你已开启 Agent 自主表达模式。当前身体（{body_name}）可用的已编排表达方案：{listing}。"
                         "每收到一条新的用户发言或自主在场观察，判断是否明显符合其中某个方案的触发时刻："
                         "符合时调用 trigger_expression 选择该方案，再用自然口语回复；"
                         "普通闲聊没有明显对应方案、或用户要求安静/不要动时，直接说话即可，不要机械重复。"
                         "每轮最多调用一次，拿到工具结果后直接说出本轮回复。")
            comp = self.studio.companion_state
            if handoff and comp.get("last_expression") and comp.get("last_body") != body:
                prev_name = "Go2" if comp["last_body"] == "go2" else "Mini"
                text += f"\n跨身体状态延续：刚才在 {prev_name} 上表达过「{comp['last_expression']}」，请保持同一陪伴者的语气与节奏。"
        elif self.mini_gesture_tool_enabled:
            text += ("\n你通过语音和动作一起回应。每收到一条新的用户发言，都重新判断是否伴随动作。"
                     "用户直接请你做预设动作时，调用 schedule_mini_gesture，再用口语回复。"
                     "普通交谈也可用点头表示收到或赞同、歪头表达好奇、开心回应好消息。"
                     "避免机械重复。没有合适动作或用户要求不动时就直接说话。"
                     "每条用户发言最多选一次。拿到工具结果后说出本轮回复，下一条发言重新判断。")
        if history:
            text += "\n\n此前的对话记录（同一份共享记忆，可能来自另一个身体）：\n" + history
        return text

    def _studio_signature(self, repertoire=None):
        if self.studio is None or not self.cfg:
            return None
        enabled = bool(
            self.motion_context_only and self.studio.agent_mode
            and supports_mini_gesture_tool(self.cfg["realtime_model"])
        )
        if not enabled:
            return (False, self.body)
        rep = repertoire if repertoire is not None else self.studio.agent_catalog(self.body)
        return (True, self.studio.autonomy_level, self.body, rep["hardware"],
                tuple((e["id"], e["version"], e["name"], e["intent"], e.get("moment", "reply"), e.get("tone", ""))
                      for e in rep["eligible"]))

    async def refresh_studio_tool(self):
        if not (self._stream_allowed() and self.studio is not None and self.cfg):
            return
        if self.phase != "listening" or self.response is not None:
            return
        sig = self._studio_signature()
        if sig == self.studio_tool_signature:
            return
        self.studio_tool_signature = sig
        self.studio_tool_enabled = bool(sig and sig[0])
        if self.studio_tool_enabled:
            self.mini_gesture_tool_enabled = False
            eligible = self.studio.agent_catalog(self.body)["eligible"]
            tools = [studio_expression_tool(eligible)] if eligible else []
        else:
            self.mini_gesture_tool_enabled = bool(
                self.motion_context_only and self.motion and self.body == "reachy"
                and getattr(self.motion, "agent_allowed", True)
                and supports_mini_gesture_tool(self.cfg["realtime_model"])
            )
            if self.mini_gesture_tool_enabled:
                catalog = self.action_agent.catalog("reachy")
                tools = [mini_gesture_tool(catalog)] if catalog else []
                self.mini_tool_ids = tuple(g["id"] for g in catalog)
            else:
                tools = []
        await self.client.send({"type": "session.update",
                                "session": {"tools": tools, "instructions": self._instructions(False)}})
        with contextlib.suppress(RuntimeError):
            self.controller.emit("realtime_studio_tools_updated", body=self.body, enabled=self.studio_tool_enabled,
                                 count=len(tools[0]["function"]["parameters"]["properties"]["expression_id"]["enum"])
                                 if self.studio_tool_enabled and tools else 0)

    async def refresh_instructions(self):
        """Send the current instructions again (a rehearsed design's scenario context changed mid-call)."""
        if not self._stream_allowed():
            return
        await self.client.send({"type": "session.update", "session": {"instructions": self._instructions(False)}})
        with contextlib.suppress(RuntimeError):
            self.controller.emit("realtime_instructions_updated", **self.controller.expression_ref(self.body))

    async def _refresh_mini_gesture_tool(self):
        if not (self.mini_gesture_tool_enabled and self.phase == "listening"
                and self.response is None and self._stream_allowed()):
            return
        featured = tuple(self.motion.mini_featured)
        if featured == self.mini_tool_ids:
            return
        catalog = self.action_agent.catalog("reachy")
        tools = [mini_gesture_tool(catalog)] if catalog else []
        await self.client.send({"type": "session.update", "session": {"tools": tools}})
        self.mini_tool_ids = featured

    def _mark_memory(self):
        memory = self.controller.memory
        self.memory_mark = len(memory.turns), memory.revision

    # ---------- microphone ----------
    def _apply_noise_gate(self, piece):
        """Mute sub-threshold ambient noise to silence PCM while preserving timing for cloud VAD."""
        if self.noise_gate <= 0:
            return piece
        cutoff = (self.noise_gate / 100.0) * GATE_MAX_RMS
        if pcm_rms(piece) >= cutoff:
            self.gate_hold = GATE_HOLD_CHUNKS
            return piece
        if self.gate_hold > 0:
            self.gate_hold -= 1
            return piece
        self.stats["gated_mic_ms"] += len(piece) * 1000 // (IN_RATE * 2)
        return bytes(len(piece))

    async def feed_mic(self, pcm):
        if not self._stream_allowed():
            return
        if len(pcm) % 2 or len(pcm) > IN_RATE * 2:
            return
        if self.speaking() and not self.barge:
            self.stats["dropped_mic_ms"] += len(pcm) * 1000 // (IN_RATE * 2)
            self.mic.clear()
            self.gate_hold = 0
            return
        self.mic.extend(pcm)
        while len(self.mic) >= APPEND_BYTES:
            piece = bytes(self.mic[:APPEND_BYTES])
            del self.mic[:APPEND_BYTES]
            piece = self._apply_noise_gate(piece)
            await self.client.send({"type": "input_audio_buffer.append", "audio": base64.b64encode(piece).decode()})

    async def cut(self):
        """Stop the current reply but stay in the call."""
        if not self.active:
            return
        await self._interrupt("operator_cut")
        if self.adapter:
            await self.adapter.stop()

    async def _interrupt(self, reason):
        self.action_agent.reset_turn()
        response = self.response
        self._stop_audio(reason)
        if response and not response["barged"]:
            response["barged"] = True
            with contextlib.suppress(Exception):
                await self.client.send({"type": "response.cancel"})
        await self._tell({"type": "flush"})
        if self.phase == "speaking":
            await self._set_phase("listening")
        self.stats["barge_ins"] += 1
        self.controller.emit("realtime_interrupted", reason=reason)

    # ---------- cloud events ----------
    async def _on_event(self, event):
        kind = event.get("type", "")
        c = self.controller
        if not self.active:
            return
        if kind == "_closed":
            message = "实时通话已断开" + ("：" + self.last_error if self.last_error else "（服务端关闭了连接）")
            if self.ready:
                await self.end("cloud_closed", message)
            else:
                self._reject_handshake(message)
            return
        if kind == "session.created":
            self.session_created.set()
            return
        if kind == "session.updated":
            self.session_updated.set()
            return
        if kind == "error":
            error = event.get("error") or {}
            code = str(error.get("code", ""))
            raw = str(error.get("message", "实时通话服务返回错误"))
            if "cancel" in code.lower() or "no active response" in raw.lower():
                return
            self.last_error = message = explain(raw)
            c.emit("realtime_error", code=code, message=raw[:200])
            if not self.ready:
                self._reject_handshake("实时通话配置被拒绝：" + message)
            else:
                await self._tell({"type": "error", "message": message})
            return
        if not self._stream_allowed():
            return
        if kind == "input_audio_buffer.speech_started":
            if self.speaking() and self.barge:
                await self._interrupt("barge_in")
            self.speech_item = event.get("item_id") or uuid.uuid4().hex
            self.action_agent.reset_turn(self.speech_item, wait_for_transcript=True)
            self.action_agent.note_user_speech_start(self.speech_item)
            self.pending_transcripts[self.speech_item] = []
            await self._set_phase("user_speaking")
        elif kind == "input_audio_buffer.speech_stopped":
            self.reply_item = event.get("item_id") or self.speech_item
            self.user_stopped_at = time.monotonic()
            self.action_agent.note_user_speech_stop()
            await self._set_phase("thinking")
        elif kind == "conversation.item.input_audio_transcription.delta":
            self.user_partial = str(event.get("text", "")) + str(event.get("stash", ""))
            await self._tell({"type": "caption", "who": "user", "text": self.user_partial, "final": False})
        elif kind == "conversation.item.input_audio_transcription.completed":
            text = str(event.get("transcript", "")).strip()
            self.user_partial = ""
            if text:
                with contextlib.suppress(ValueError):
                    c.memory.add("user", text[:2000], self.body, "realtime_asr")
                    c.emit("user_input", characters=len(text), revision=c.memory.revision, source="realtime_asr")
                self._mark_memory()
                self.action_agent.observe(event.get("item_id") or self.speech_item, text)
                await self._tell({"type": "caption", "who": "user", "text": text, "final": True})
            self._flush_replies(event.get("item_id") or self.speech_item)
        elif kind == "conversation.item.input_audio_transcription.failed":
            self._flush_replies(event.get("item_id") or self.speech_item)
            c.emit("realtime_transcription_failed")
        elif kind == "response.created":
            response = event.get("response") or {}
            item = self.reply_item or self.speech_item
            if self.response and response.get("id") and response["id"] == self.response["id"]:
                return
            if item and item == self.last_spoken_item:
                c.emit("realtime_duplicate_reply_skipped")
                return
            if self.response:
                await self._finish_response({"status": "cancelled"})
            self.response = {"id": response.get("id"), "text": "", "audio": False,
                             "barged": False, "request": uuid.uuid4().hex, "body": self.body,
                             "user_item": item}
            self.agent_partial = ""
        elif kind.startswith("response.") and not self._matches_response(event):
            return
        elif kind == "response.function_call_arguments.done" and (
                self.mini_gesture_tool_enabled or self.studio_tool_enabled):
            call_id = event.get("call_id")
            if self.response and event.get("response_id") == self.response["id"] and isinstance(call_id, str) and call_id:
                self.response.setdefault("gesture_calls", {}).setdefault(call_id, event)
        elif kind == "response.audio.delta":
            await self._audio(event.get("delta", ""))
        elif kind == "response.audio_transcript.delta":
            if self.response and not self.response["barged"]:
                self.agent_partial += str(event.get("delta", ""))
                await self._tell({"type": "caption", "who": "agent", "text": self.agent_partial, "final": False,
                                  "body": self.body})
        elif kind == "response.audio_transcript.done":
            if self.response:
                self.response["text"] = str(event.get("transcript", "")) or self.agent_partial
        elif kind == "response.audio.done":
            if self.source is not None:
                with self._locked():
                    self.source.end_stream()
        elif kind == "response.done":
            response = self.response
            info = event.get("response") or {}
            await self._finish_response(info)
            if response.get("gesture_calls") and info.get("status") == "completed":
                await self._resume_after_gesture_tool(response)

    async def _resume_after_gesture_tool(self, response):
        item = response["user_item"]
        if (not self._stream_allowed() or response["barged"] or not item
                or item != (self.speech_item or self.reply_item)):
            return
        client = self.client
        followup = self.gesture_followup_item != item
        self.gesture_followup_item = item
        for index, (call_id, call) in enumerate(response["gesture_calls"].items()):
            result = "同一轮只安排一个预设动作。"
            if followup and index == 0:
                result = "未知动作工具。"
                if call.get("name") == STUDIO_EXPRESSION_TOOL and self.studio_tool_enabled:
                    result = self.action_agent.schedule_studio_expression(item, call.get("arguments"))
                elif call.get("name") == MINI_GESTURE_TOOL and self.mini_gesture_tool_enabled:
                    result = self.action_agent.schedule_mini_gesture(item, call.get("arguments"))
            if response["audio"]:
                result += "本轮语音已经发出，请结束本轮。"
            elif followup:
                result += "请说出本轮回复。"
            await client.send({"type": "conversation.item.create", "item": {
                "type": "function_call_output", "call_id": call_id, "output": result,
            }})
        if followup and not response["audio"] and self.client is client and self._stream_allowed():
            await self._set_phase("thinking")
            await client.send({"type": "response.create"})

    def _reject_handshake(self, message):
        if not self.handshake_error:
            self.handshake_error = message
        self.session_created.set()
        self.session_updated.set()

    def _matches_response(self, event):
        response_id = event.get("response_id") or (event.get("response") or {}).get("id")
        return self.response is not None and (not response_id or response_id == self.response["id"])

    async def _audio(self, encoded):
        response = self.response
        if response is None or response["barged"] or self.source is None:
            return
        try:
            pcm = base64.b64decode(encoded)
        except (ValueError, TypeError):
            return
        if not pcm:
            return
        out, self.last_sample = upsample(pcm, self.last_sample if response["audio"] else 0)
        if not response["audio"]:
            if self.playback:
                self._stop_audio("next_reply")
            self.playback = response
        with self._locked():
            if not response["audio"]:
                if self.source.busy:
                    self.source.stop("realtime_reply")
                self.source.begin_stream(response["request"])
            try:
                queued = self.source.feed(out)
            except ValueError:
                queued = False
        if not queued:
            self._stop_audio("overflow")
            await self._interrupt("audio_unavailable")
            await self._tell({"type": "error", "message": "实时回复音频已停止，请再试一次"})
            return
        if not response["audio"]:
            response["audio"] = True
            self.last_spoken_item = response["user_item"]
            latency = round((time.monotonic() - self.user_stopped_at) * 1000) if self.user_stopped_at else None
            self.controller.emit("realtime_first_audio", latency_ms=latency, body=self.body)
            await self._set_phase("speaking")
            if self.playback is not response or not self._stream_allowed():
                return
            if (self.motion_preset and self.motion is not None
                    and (self.motion_launch is None or self.motion_launch.done())):
                self.motion_launch = asyncio.create_task(
                    self._linked_motion(self.body, self.motion_preset, response))
        await self._tell({"type": "level", "values": levels(pcm), "body": self.body})

    async def _linked_motion(self, body, preset, response):
        """Start the operator-chosen gesture of the speaking body with this reply's first audio."""
        if self.playback is not response or not self._stream_allowed():
            return
        step = {"type": "move" if body == "reachy" else "go2_move", "preset": preset}
        try:
            # Same rule as recorded replies: a Go2 candidate never fires automatically,
            # and each Go2 gesture still needs its own operator permission.
            self.motion.preflight_preset(body, preset)
            await self.motion.start([step], independent=True, actor="dialogue")
            self.motion_task = self.motion.task
            self.motion_notice = None
        except ValueError as exc:
            message = "联动动作未执行：" + str(exc)
            with contextlib.suppress(RuntimeError):
                self.controller.emit("realtime_motion_skipped", body=body, preset=preset)
            if message != self.motion_notice:  # tell once, not on every reply of the call
                self.motion_notice = message
                await self._tell({"type": "error", "message": message})

    async def _cancel_linked_motion(self):
        launch, self.motion_launch = self.motion_launch, None
        if launch and not launch.done():
            launch.cancel()
            await asyncio.gather(launch, return_exceptions=True)
        task, self.motion_task = self.motion_task, None
        if task and task is self.motion.task and not task.done():
            self.motion.cancel.set()

    async def _finish_response(self, info):
        response, self.response = self.response, None
        if self.source is not None and self.playback is response:
            with self._locked():
                self.source.end_stream()
        status = info.get("status")
        if status in {"cancelled", "incomplete", "failed"} and self.playback is response:
            self._stop_audio("response_" + status)
        text = response["text"] or self.agent_partial
        if not text:
            for item in info.get("output") or []:
                for content in item.get("content") or []:
                    text = text or content.get("transcript") or content.get("text") or ""
        self.agent_partial = ""
        response["text"] = text.strip()
        response["status"] = status
        if response["text"]:
            self._queue_reply(response)
            await self._tell({"type": "caption", "who": "agent", "text": response["text"],
                              "final": True, "body": response["body"]})
        if self.phase in {"thinking", "speaking"} and not self._source_busy():
            await self._set_phase("listening")
        self.action_agent.note_activity(user_spoke=False)

    def _queue_reply(self, response):
        item = response["user_item"]
        if item in self.pending_transcripts:
            self.pending_transcripts[item].append(response)
        else:
            self._record_reply(response)

    def _flush_replies(self, item):
        for reply in self.pending_transcripts.pop(item, ()):
            self._record_reply(reply)

    def _record_reply(self, response):
        c = self.controller
        text, status = response["text"], response["status"]
        delivery = response.get("delivery")
        if delivery is None:
            if status == "failed":
                delivery = "failed"
            elif not response["audio"]:
                delivery = "cancelled"
            else:
                delivery = "playing" if self.playback is response and self._source_busy() else "source_completed"
        with contextlib.suppress(ValueError):
            response["turn"] = c.memory.add("assistant", text[:2000], response["body"], "realtime_omni", delivery)
            c.emit("realtime_reply", body=response["body"], characters=len(text), status=status, delivery=delivery)
        self._mark_memory()
        self.stats["turns"] += 1

    def _settle_output(self, reason):
        self._stop_audio(reason)
        response, self.response = self.response, None
        if response:
            response["text"] = (response["text"] or self.agent_partial).strip()
            if response["text"]:
                response["status"] = "incomplete"
                self._queue_reply(response)
        self.user_partial = self.agent_partial = ""
        self.speech_item = self.reply_item = self.user_stopped_at = None
        self.last_spoken_item = None
        self.gesture_followup_item = None
        self.gate_hold = 0
        self.mic.clear()
        for item in list(self.pending_transcripts):
            self._flush_replies(item)

    # ---------- watcher ----------
    async def _watch(self):
        c = self.controller
        try:
            while self.active:
                await asyncio.sleep(0.1)
                if c.state in {"paused", "fault", "ended", "idle"} or c.mode != "model_auto":
                    await self.end("workbench_" + (c.state if c.mode == "model_auto" else "woz"))
                    return
                if not self.suspended and c.state == "ready" and c.body != self.body:
                    await self.end("body_changed", "实时通话的输出身体已改变，请重新开始通话")
                    return
                turns, revision = len(c.memory.turns), c.memory.revision
                if self.memory_mark and turns == self.memory_mark[0] and revision != self.memory_mark[1]:
                    await self.end("memory_changed", "对话记忆已更改，请重新开始通话")
                    return
                await self.action_agent.tick()
                await self.action_agent.tick_autonomy()
                if self.playback and not self._source_busy():
                    if self.action_agent.item and self.action_agent.item == self.playback['user_item']:
                        if (self.action_agent.preset or self.action_agent.expression_id
                                or (self.action_agent.plan and not self.action_agent.plan.done())):
                            self.action_agent.note = '语音已播完，本轮跳过动作'
                            c.emit('call_gesture_skipped', body=self.body, reason='audio_finished')
                        self.action_agent.reset_turn()
                    self._set_delivery(self.playback, "source_completed")
                    self.playback = None
                    self.speaking_until = time.monotonic() + ECHO_TAIL_S
                if self.phase == "speaking" and not self._source_busy() and self.response is None:
                    await self._set_phase("listening")
                await self.refresh_studio_tool()
                await self._refresh_mini_gesture_tool()
                await self.action_agent.tick_idle()
        except asyncio.CancelledError:
            raise
        except Exception:
            await self.end("watch_failed", "实时通话异常结束")

    async def suspend_for_switch(self):
        if not self.active:
            return
        self.suspended = True
        self.action_agent.reset_turn()
        await self._cancel_linked_motion()
        self._settle_output("body_switch")
        await self._set_phase("connecting")
        await self._tell({"type": "flush"})

    async def switch_body(self, body, continue_dialogue=False):
        if not self.active:
            return
        try:
            self.ready = False
            await self._close_cloud()
            self.body = body
            await self._bind_output(body)
            await self._open_cloud(handoff=True)
            self.suspended = False
            self.action_agent.note_activity(user_spoke=False)
            self.controller.emit("realtime_body_changed", body=body, **self.controller.expression_ref(body))
            await self._set_phase("listening")
            if continue_dialogue and any(turn.role == "user" and not turn.deleted and turn.context_valid
                                         for turn in self.controller.memory.turns):
                self.reply_item = uuid.uuid4().hex
                self.action_agent.reset_turn(self.reply_item)
                if not self.mini_gesture_tool_enabled:
                    self.action_agent.observe(self.reply_item)
                await self.client.send({"type": "response.create"})
        except asyncio.CancelledError:
            await self.end("body_switch_cancelled")
            raise
        except Exception as exc:
            message = str(exc) if isinstance(exc, (ValueError, RealtimeError)) else "切换身体后实时通话连接失败"
            await self.end("body_switch_failed", message)
