"""Workshop dialogue controller; shared memory, providers and explicit body audio routing."""
import asyncio
import contextlib
import json
from pathlib import Path
import time
import uuid
from datetime import datetime, timezone

from .memory import MemoryStore
from .providers import ProviderError, asr_wav
from .workshop_speech import WorkshopSpeech

BODIES = {"reachy": "Reachy Mini", "go2": "Go2"}


class SimulatedBodies:
    def __init__(self):
        self.available = {"reachy": True, "go2": True}
        self.stop_confirmed = True

    async def stop(self):
        if not self.stop_confirmed:
            raise RuntimeError("模拟设备未确认停止")
        return True

    def ready(self, body):
        return self.available.get(body, False)


class WorkshopController:
    def __init__(self, runtime, providers, synth=None, bodies=None):
        self.runtime = Path(runtime)
        self.providers = providers
        self.synth = synth or WorkshopSpeech(self.runtime / "cache", providers)
        self.bodies = bodies or SimulatedBodies()
        self.memory = MemoryStore()
        self.body, self.epoch = "reachy", 0
        self.state, self.mode = "idle", "model_auto"
        self.group, self.error = "TEST", None
        self.pending = None
        self.cancelled_pending = None
        self.request_id = None
        self.audio = None
        self.events = []
        self.logfile = None
        self.log_error = False
        self.lock = asyncio.Lock()
        self.client_seen = time.monotonic()
        # The studio design being rehearsed in the conversation (intent + per-body notes/tone go to the model).
        self.expression = None
        self.cleanup_task = None
        if hasattr(self.bodies, "attach"):
            self.bodies.attach(self.hardware_event)

    def emit(self, event, **fields):
        record = {"seq": len(self.events) + 1, "utc": datetime.now(timezone.utc).isoformat(),
                  "monotonic_s": round(time.monotonic(), 6), "event": event,
                  "session_id": self.memory.session_id, "body": self.body,
                  "group": self.group, "mode": self.mode, "epoch": self.epoch, **fields}
        if self.logfile and not self.log_error:
            try:
                with self.logfile.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(record, ensure_ascii=False) + "\n")
            except OSError as exc:
                # Logging can fail after a physical stream has already started.
                # Invalidate the source and stop it independently of logging.
                self.log_error = True
                self.epoch += 1
                if self.audio:
                    self.memory.get(self.audio["turn_id"]).delivery = "failed"
                self.audio = self.request_id = None
                self.body, self.state, self.error = None, "fault", "日志无法写入，请检查磁盘并建立新场次"
                if self.pending and not self.pending.done() and self.pending is not asyncio.current_task():
                    self.pending.cancel()
                    self.cancelled_pending = self.pending
                self.cleanup_task = asyncio.create_task(self._hush())
                raise RuntimeError("日志无法写入，已停止本次输出") from exc
        self.events.append(record)

    def voice_profile(self):
        describe = getattr(self.synth, "profile", None)
        return describe() if describe else {"id": "test-injected", "label": "测试声线", "engine": "test"}

    def simulation(self, body=None):
        target = self.body if body is None else body
        if hasattr(self.bodies, "is_preview"):
            return self.bodies.is_preview(target if target in BODIES else None)
        return getattr(self.bodies, "mode", "preview") == "preview"

    def body_mode(self, body):
        return "preview" if self.simulation(body) else "hardware"

    def body_modes(self):
        return {body: self.body_mode(body) for body in BODIES}

    def output_mode(self):
        modes = set(self.body_modes().values())
        return next(iter(modes)) if len(modes) == 1 else "mixed"

    def hardware_event(self, event, **fields):
        request = fields.get("request_id")
        current = bool(self.audio and request == self.audio["request_id"]
                       and self.audio["epoch"] == self.epoch and fields.get("body") == self.body)
        if current:
            turn = self.memory.get(self.audio["turn_id"])
            if event in {"device_audio_accepted", "device_audio_started"}:
                turn.delivery, self.state = "playing", "speaking"
            elif event == "device_audio_source_completed":
                turn.delivery, self.state = "source_completed", "ready"
            elif event == "device_audio_estimated_completed":
                turn.delivery, self.state = "estimated_completed", "ready"
        if event == "device_connection_lost" and not self.simulation(fields.get("body")) and fields.get("body") == self.body:
            self._cancel("active_device_lost")
            self.body, self.state, self.error = None, "fault", "当前身体失联，已停止自动输出，请重新连接并选择身体"
            self.cleanup_task = asyncio.create_task(self._hush())
        try:
            self.emit(event, **fields)
        except RuntimeError:
            if not self.log_error:
                raise

    async def _hush(self):
        with contextlib.suppress(Exception):
            await asyncio.wait_for(self.bodies.stop(), 20)

    async def check_client_lease(self):
        if not self.simulation(self.body) and (self.pending and not self.pending.done() or self.state == "speaking"):
            if time.monotonic() - self.client_seen > 12:
                await self.stop(pause=True)
                self.emit("operator_page_timeout")

    async def connect_body(self, body, values):
        if not hasattr(self.bodies, "connect"):
            raise ValueError("当前为注入的测试适配器")
        self.bodies.validate(body, values)
        await self.stop()
        await self.bodies.connect(body, values)

    async def disconnect_body(self, body):
        if not hasattr(self.bodies, "disconnect"):
            raise ValueError("当前为注入的测试适配器")
        with contextlib.suppress(ValueError):
            await self.stop()
        await self.bodies.disconnect(body)

    async def set_output(self, mode, body=None):
        if mode not in {"preview", "hardware"} or not hasattr(self.bodies, "mode"):
            raise ValueError("请选择电脑排练或机器人机身")
        if body is not None and body not in BODIES:
            raise ValueError("请选择 Reachy 或 Go2")
        await self.stop()
        if hasattr(self.bodies, "set_mode"):
            self.bodies.set_mode(mode, body)
        elif body is None:
            self.bodies.mode = mode
        else:
            raise ValueError("当前测试适配器不支持分身体切换")
        self.emit("output_mode_changed", output_mode=self.output_mode(), target_body=body,
                  body_modes=self.body_modes())

    async def device_volume(self, body, level=None):
        if body not in BODIES or level is not None and (type(level) is not int or not 0 <= level <= (100 if body == "reachy" else 10)):
            raise ValueError("音量范围无效")
        if level is not None:
            await self.stop()
        return await self.bodies.volume(body, level)

    def confirm_audible(self, request):
        if not self.audio or self.simulation(self.audio["body"]) or self.audio["request_id"] != request or self.audio["epoch"] != self.epoch:
            raise ValueError("这条机身播放请求已失效")
        turn = self.memory.get(self.audio["turn_id"])
        if turn.delivery not in {"source_completed", "estimated_completed"}:
            raise ValueError("请等待源端结束后，确认听到了机身完整播放")
        turn.delivery = "operator_confirmed"
        self.emit("operator_audibility_confirmed", request_id=request, body=self.audio["body"],
                  completion_basis="operator_observed", hardware_audibility="confirmed")

    def snapshot(self):
        return {"session_id": self.memory.session_id, "revision": self.memory.revision,
                "group": self.group, "body": self.body, "body_label": BODIES.get(self.body, "无"),
                "body_epoch": self.epoch, "state": self.state, "mode": self.mode,
                "simulation": self.simulation(), "output_mode": self.output_mode(),
                "body_modes": self.body_modes(),
                "devices": self.bodies.snapshot() if hasattr(self.bodies, "snapshot") else {},
                "error": self.error, "voice_profile": self.voice_profile(),
                "bodies": {b: self.bodies.ready(b) for b in BODIES},
                "turns": self.memory.snapshot(), "audio": (
                    {k: v for k, v in self.audio.items() if k != "path"} if self.audio else None),
                "live": self.live.snapshot() if getattr(self, "live", None) else None,
                "events": self.events[-20:]}

    def tone(self, body):
        expression = self.expression
        return (expression.get("tones") or {}).get(body, "") if expression else ""

    def expression_context(self, body):
        expression = self.expression
        if not expression:
            return {"intent": "", "notes": "", "tone": ""}
        return {
            "intent": expression.get("intent", ""),
            "notes": (expression.get("notes") or {}).get(body, ""),
            "tone": (expression.get("tones") or {}).get(body, ""),
        }

    def expression_ref(self, body):
        expression = self.expression
        ctx = self.expression_context(body)
        if not expression or not any(ctx.values()):
            return {}
        ref = {"expression_design": expression["design_id"], "expression_version": expression["version"]}
        if ctx["intent"]:
            ref["expression_intent_characters"] = len(ctx["intent"])
        if ctx["notes"]:
            ref["expression_notes_characters"] = len(ctx["notes"])
        if ctx["tone"]:
            ref["expression_tone_characters"] = len(ctx["tone"])
        return ref

    def _cancel(self, reason):
        self.epoch += 1
        if self.pending and not self.pending.done() and self.pending is not self.cancelled_pending:
            self.pending.cancel()
            self.cancelled_pending = self.pending
        if self.audio:
            turn = self.memory.get(self.audio["turn_id"])
            if turn.delivery not in {"preview_completed", "operator_confirmed", "source_completed", "estimated_completed"}:
                turn.delivery = "interrupted" if turn.delivery == "playing" else "cancelled"
        self.audio = None
        self.error = None
        self.request_id = None
        self.emit("tasks_cancelled", reason=reason)

    async def new_session(self, group="TEST"):
        if not isinstance(group, str) or not group or len(group) > 40:
            raise ValueError("场次代号须为 1–40 个字符")
        async with self.lock:
            self._cancel("new_session")
            token = self.epoch
            self.state, self.body = "switching", None
        try:
            await asyncio.wait_for(self.bodies.stop(), 20)
        except Exception as exc:
            self.state, self.error = "fault", "停止未确认，未建立新场次"
            raise ValueError(self.error) from exc
        async with self.lock:
            if self.epoch != token:
                return
            self.memory, self.group = MemoryStore(), group
            self.body, self.state, self.mode = "reachy", "ready", "model_auto"
            self.events = []
            folder = self.runtime / "sessions" / self.memory.session_id
            folder.mkdir(parents=True, exist_ok=True)
            self.logfile = folder / "events.jsonl"
            self.log_error = False
            self.emit("session_started", simulation=self.simulation())

    async def stop(self, pause=False):
        async with self.lock:
            self._cancel("pause" if pause else "operator_stop")
            token = self.epoch
            self.state = "stopping"
        try:
            await asyncio.wait_for(self.bodies.stop(), 20)
        except Exception as exc:
            if self.epoch == token:
                self.body, self.state, self.error = None, "fault", "停止未确认，请检查设备"
            raise ValueError("停止未确认，请检查设备") from exc
        async with self.lock:
            if self.epoch != token:
                raise ValueError("本操作已被后续操作取消")
            if not self.log_error:
                self.state = ("paused" if pause else "ready") if self.logfile else "idle"

    async def switch(self, body, continue_dialogue=False):
        if body not in BODIES:
            raise ValueError("请选择 Reachy 或 Go2")
        async with self.lock:
            self._cancel("body_switch")
            token = self.epoch
            self.state, self.body = "switching", None
        try:
            await asyncio.wait_for(self.bodies.stop(), 20)
            if not self.bodies.ready(body):
                raise ValueError("目标身体未就绪")
        except Exception as exc:
            if self.epoch == token:
                self.state, self.error = "fault", "切换失败：停止未确认或目标未就绪"
                self.emit("switch_failed")
            raise ValueError("切换失败，请检查停止状态及目标身体") from exc
        async with self.lock:
            if self.epoch != token:
                return
            self.body, self.state = body, "ready"
            self.emit("body_switched", memory_revision=self.memory.revision)
        if continue_dialogue and self.mode == "model_auto":
            await self.reply(handoff=True)

    def _allowed(self):
        if self.log_error or not self.logfile or self.state in {"idle", "paused", "switching", "stopping", "fault", "ended"} or not self.body:
            raise ValueError("请建立场次并选择就绪的身体；暂停后先恢复")
        if not self.bodies.ready(self.body):
            raise ValueError("当前身体未就绪")

    async def submit(self, text):
        text = self.memory.validate(text)
        self._allowed()
        await self.stop()
        async with self.lock:
            self._allowed()
            self._cancel("new_input")
            self.memory.add("user", text, self.body, "keyboard")
            self.emit("user_input", characters=len(text), revision=self.memory.revision,
                      source="keyboard")
        return await self.reply() if self.mode == "model_auto" else None

    async def reply(self, handoff=False):
        self._allowed()
        await self.stop()
        async with self.lock:
            self._allowed()
            if self.mode != "model_auto":
                raise ValueError("当前为人工接管，请先恢复模型模式")
            ctx = self.expression_context(self.body)
            messages = self.memory.context(BODIES[self.body], handoff, ctx["tone"],
                                           intent=ctx["intent"], notes=ctx["notes"])
            self._cancel("new_model_request")
            request = uuid.uuid4().hex
            self.request_id, self.state = request, "generating"
            epoch, revision = self.epoch, self.memory.revision
            self.pending = asyncio.create_task(self._generate(request, epoch, revision, messages))
            return request

    def _current(self, request, epoch, revision):
        return (self.request_id == request and self.epoch == epoch and
                self.memory.revision == revision and self.body is not None)

    async def submit_audio(self, data, expected_epoch=None):
        if not data or len(data) > 4 * 1024 * 1024:
            raise ValueError("录音为空或超过 4 MB")
        self._allowed()
        if expected_epoch is not None and expected_epoch != self.epoch:
            raise ValueError("录音期间身体或场次已改变，请重新录音")
        await self.stop()
        async with self.lock:
            self._allowed()
            if self.mode != "model_auto":
                raise ValueError("请先恢复模型模式再语音输入")
            self._cancel("new_voice_input")
            request = uuid.uuid4().hex
            self.request_id, self.state = request, "transcribing"
            self.pending = asyncio.create_task(self._recognize(
                request, self.epoch, self.memory.revision, data))
            return request

    async def _recognize(self, request, epoch, revision, data):
        try:
            wav = await asyncio.to_thread(asr_wav, data)
            recognized = await self.providers.transcribe(wav)
            if not self._current(request, epoch, revision):
                return
            text = self.memory.validate(recognized["text"])
            self.memory.add("user", text, self.body, "qwen_asr")
            self.emit("user_input", source="qwen_asr", characters=len(text),
                      revision=self.memory.revision, model=recognized.get("model"))
            revision = self.memory.revision
            ctx = self.expression_context(self.body)
            messages = self.memory.context(BODIES[self.body], tone=ctx["tone"],
                                           intent=ctx["intent"], notes=ctx["notes"])
            self.state = "generating"
            await self._generate(request, epoch, revision, messages)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._failed(request, epoch, exc)

    async def _generate(self, request, epoch, revision, messages):
        turn = None
        try:
            self.emit("model_requested", request_id=request, context_revision=revision,
                      message_count=len(messages), **self.expression_ref(self.body))
            result = await self.providers.generate(messages)
            if not self._current(request, epoch, revision):
                return
            text = self.memory.validate(result["text"])
            if len(text) > 500:
                raise ValueError("模型回复超过语音长度上限")
            turn = self.memory.add("assistant", text, self.body, "model_auto", "pending")
            revision = self.memory.revision
            self.emit("model_responded", request_id=request, turn_id=turn.id,
                      model=result.get("model"), provider_request_id=result.get("provider_request_id"))
            await self._synthesize(turn, request, epoch, revision)
        except asyncio.CancelledError:
            if turn and turn.delivery == "pending":
                turn.delivery = "cancelled"
            raise
        except Exception as exc:
            if turn:
                turn.delivery = "failed"
            self._failed(request, epoch, exc)

    async def _synthesize(self, turn, request, epoch, revision):
        self.state = "synthesizing"
        path = await self.synth.synthesize(turn.text)
        if not self._current(request, epoch, revision):
            turn.delivery = "cancelled"
            return
        turn.delivery = "ready"
        self.audio = {"request_id": request, "turn_id": turn.id, "body": self.body,
                      "epoch": epoch, "path": Path(path)}
        if self.simulation(self.body):
            self.state = "ready"
            self.emit("preview_ready", request_id=request, hardware_audibility="not_measured",
                      voice=self.voice_profile()["id"], tts=getattr(self.synth, "last_receipt", {}))
        else:
            self.state = "speaking"
            self.emit("device_audio_requested", request_id=request, body=self.body,
                      voice=self.voice_profile()["id"], tts=getattr(self.synth, "last_receipt", {}))
            await self.bodies.play(self.body, path, request)
            if not self._current(request, epoch, revision):
                turn.delivery = "interrupted"

    def _failed(self, request, epoch, exc):
        if self.request_id == request and self.epoch == epoch:
            self.error = str(exc) if isinstance(exc, (ProviderError, ValueError)) else "本次处理失败，请重试或人工接管"
            if not self.simulation(self.body) and self.audio:
                self.body, self.state = None, "fault"
                self.cleanup_task = asyncio.create_task(self._hush())
            else:
                self.state = "ready"
            self.emit("operation_failed", error_type=type(exc).__name__)

    async def takeover(self):
        await self.stop()
        self.mode = "woz"
        self.emit("woz_takeover")

    async def resume(self):
        await self.stop()
        self.mode = "model_auto"
        self.emit("model_mode_resumed")

    async def manual_reply(self, text):
        text = self.memory.validate(text)
        if len(text) > 500:
            raise ValueError("人工回复最多 500 字")
        self._allowed()
        await self.stop()
        async with self.lock:
            self._allowed()
            if self.mode != "woz":
                raise ValueError("请先显式选择人工接管")
            self._cancel("manual_reply")
            turn = self.memory.add("assistant", text, self.body, "woz", "pending")
            request = uuid.uuid4().hex
            self.request_id = request
            self.emit("woz_reply", turn_id=turn.id, characters=len(text))
            self.pending = asyncio.create_task(self._manual_audio(
                turn, request, self.epoch, self.memory.revision))
            return request

    async def speak(self, text, source="woz"):
        """Say one fixed line from the current body without changing the dialogue mode.

        Used by the one-console actions: the operator (or later an agent acting as the
        wizard) speaks a line in either mode. The turn keeps its source, so transcripts,
        logs and the model context can tell it apart from model replies.
        """
        if source not in {"woz", "agent"}:
            raise ValueError("语音来源无效")
        text = self.memory.validate(text)
        if len(text) > 500:
            raise ValueError("一句话最多 500 字")
        self._allowed()
        await self.stop()
        async with self.lock:
            self._allowed()
            self._cancel("console_say")
            turn = self.memory.add("assistant", text, self.body, source, "pending")
            request = uuid.uuid4().hex
            self.request_id = request
            self.emit("console_say", turn_id=turn.id, characters=len(text), source=source)
            self.pending = asyncio.create_task(self._manual_audio(
                turn, request, self.epoch, self.memory.revision))
            return request

    async def _manual_audio(self, turn, request, epoch, revision):
        try:
            await self._synthesize(turn, request, epoch, revision)
        except asyncio.CancelledError:
            turn.delivery = "cancelled"
            raise
        except Exception as exc:
            turn.delivery = "failed"
            self._failed(request, epoch, exc)

    async def edit(self, turn_id, text=None):
        await self.stop()
        async with self.lock:
            self._cancel("memory_changed")
            self.memory.edit(turn_id, text)
            self.state = "ready"
            self.emit("memory_changed", turn_id=turn_id, revision=self.memory.revision,
                      deleted=text is None)

    def playback(self, request, phase):
        if not self.audio or not self.simulation(self.audio["body"]) or self.audio["request_id"] != request:
            return False
        turn = self.memory.get(self.audio["turn_id"])
        if phase == "started":
            turn.delivery, self.state = "playing", "speaking"
        elif phase == "completed":
            turn.delivery, self.state = "preview_completed", "ready"
        else:
            turn.delivery, self.state = "interrupted", "ready"
        self.emit("preview_" + phase, request_id=request, hardware_audibility="not_measured")
        return True

    async def close(self):
        with contextlib.suppress(ValueError):
            await self.stop()
        if self.pending:
            with contextlib.suppress(asyncio.CancelledError):
                await self.pending
        if self.cleanup_task:
            await asyncio.gather(self.cleanup_task, return_exceptions=True)
        if hasattr(self.bodies, "close"):
            await self.bodies.close()
        await self.synth.close()
        self.state = "ended"
