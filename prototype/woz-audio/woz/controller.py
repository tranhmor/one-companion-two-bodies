import asyncio
import contextlib
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import time
import uuid

from .audio import PCMSource, BLOCK, RATE, SAMPLES, decode_audio, test_tone
from .speech import Synthesizer
from .transport import Transport
from .network import connection_profile
from .natural import voice_info, available

STAGES = {"desk": "桌前", "walk": "步行", "return": "返回桌前", "questionnaire": "问卷"}


class Controller:
    def __init__(self, root, data_dir=None):
        self.root = Path(root)
        self.config = json.loads((self.root / "config/experiment.json").read_text(encoding="utf-8-sig"))
        self.runtime = Path(data_dir).resolve() if data_dir else self.root / "runtime"
        self.events = []
        self.sequence = 0
        self.logfile = None
        self.log_error = None
        self.session = None
        self.condition = None
        self.stage = "desk"
        self.stage_started = time.monotonic()
        self.paused = False
        self.epoch = 0
        self.pending = None
        self.connect_task = None
        self.preparing = False
        self.connecting = False
        self.settings = {"mode": "loopback"}
        self.sources = {name: PCMSource(lambda event, _name=name, **kw:
                        self.emit(event, output=_name, **kw)) for name in ("local", "dog")}
        self.transport = None
        self.synth = Synthesizer(self.runtime / "cache", self.config.get("voice", ""),
                                 self.config.get("speech_rate", 0))
        self.mic = None
        self.mic_started = 0
        self.mic_heartbeat = 0
        self.memory = {c: {} for c in "ABC"}
        self.completed = set()
        self.lock = asyncio.Lock()
        self.audible = False
        self.cache_progress = None

    def emit(self, event, **fields):
        self.sequence += 1
        record = {"seq": self.sequence, "utc": datetime.now(timezone.utc).isoformat(),
            "monotonic_s": round(time.monotonic(), 6), "event": event,
            "session": self.session, "condition": self.condition, "stage": self.stage,
            "transport_mode": self.settings["mode"],
            **fields}
        self.events.append(record)
        self.events = self.events[-300:]
        if self.logfile and not self.log_error:
            try:
                with self.logfile.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(record, ensure_ascii=False) + "\n")
            except OSError as exc:
                # Stop experimental output if evidence can no longer be saved.
                # Schedule the flush after the current render call returns.
                self.log_error = type(exc).__name__
                self.paused = True
                for source in self.sources.values():
                    source.paused = True
                self.emit("logging_failed", error_type=self.log_error)
                with contextlib.suppress(RuntimeError):
                    asyncio.get_running_loop().call_soon(self.stop, "logging_failed")

    def target(self):
        return "dog" if self.stage == "walk" and self.condition in {"A", "B"} else "local"

    def routine(self):
        return "changed" if self.condition == "B" and self.stage == "walk" else "preserved"

    def state(self):
        target = self.target()
        source = self.sources[target]
        return {"session": self.session, "condition": self.condition, "stage": self.stage,
            "stage_label": STAGES[self.stage], "elapsed_s": int(time.monotonic() - self.stage_started) if self.condition else 0,
            "planned_s": self.config["stage_seconds"][self.stage], "target": target,
            "routine": self.routine(), "paused": self.paused, "preparing": self.preparing,
            "speaking": source.busy, "connecting": self.connecting,
            "connected": bool(self.transport and self.transport.connected),
            "output_ready": bool(self.transport and self.transport.ready_for(target)),
            "mode": self.settings["mode"], "voice": self.synth.voice,
            "network": self.settings.get("network", "ap"), "ip": self.settings.get("ip", ""),
            "voice_details": voice_info(self.synth.voice),
            "cache_progress": self.cache_progress,
            "rate": self.synth.rate, "audibility_confirmed": self.audible,
            "microphone": self.mic is not None, "log_error": self.log_error,
            "stats": self.transport.stats if self.transport else {},
            "dog_volume": getattr(self.transport, "volume", None),
            "volume_busy": bool(self.transport and getattr(self.transport, "volume_lock", None)
                                and self.transport.volume_lock.locked()),
            "completed_conditions": sorted(self.completed),
            "memory": list(self.memory.get(self.condition, {}).values()),
            "events": self.events[-60:]}

    async def configure(self, payload):
        if self.session:
            raise ValueError("请结束参与者场次后再修改连接和声音，保持场次内声音一致")
        async with self.lock:
            if self.connecting:
                raise ValueError("正在连接，请稍候或断开")
            mode = payload.get("mode", "loopback")
            if mode not in {"loopback", "local", "go2"}:
                raise ValueError("未知输出方式")
            rate = int(payload.get("rate", 0))
            if rate < -5 or rate > 5:
                raise ValueError("语速范围是 -5 至 5")
            voice = payload.get("voice", "")
            if not isinstance(voice, str) or len(voice) > 150:
                raise ValueError("语音名称无效")
            details = voice_info(voice)
            if details["engine"] == "kokoro-local" and not available(self.synth.natural_dir):
                raise ValueError("自然中文模型未就绪，请先运行 setup-natural-windows.cmd")
            network, ip = connection_profile(payload.get("network", "ap"), payload.get("ip", "")) if mode == "go2" else ("ap", "")
            await self.disconnect()
            await self.synth.close()
            self.synth.voice, self.synth.rate = voice, rate
            self.settings = {"mode": mode, "network": network,
                "ip": ip, "key_file": payload.get("key_file", "").strip(),
                "megaphone": bool(payload.get("megaphone", False))}
            self.connecting = True
            self.emit("connection_requested", mode=mode, voice=voice, rate=rate)
            self.connect_task = asyncio.create_task(self._connect())

    async def select_voice(self, voice, rate):
        if self.session:
            raise ValueError("请结束场次后再修改声音")
        if not isinstance(voice, str) or not voice or len(voice) > 150 or type(rate) is not int or not -5 <= rate <= 5:
            raise ValueError("请选择有效声线和语速")
        details = voice_info(voice)
        if details["engine"] == "kokoro-local" and not available(self.synth.natural_dir):
            raise ValueError("自然中文模型未就绪，请运行 setup-natural-windows.cmd")
        if (self.synth.voice, self.synth.rate) != (voice, rate):
            await self.synth.close()
        self.synth.voice, self.synth.rate = voice, rate

    async def _connect(self):
        transport = Transport(self.sources, self.target, self.emit, self._failed)
        self.transport = transport
        try:
            await transport.connect(self.settings)
            self.emit("transport_connected", mode=self.settings["mode"],
                      hardware_audibility="not_measured")
            if self.settings["mode"] == "go2":
                try:
                    await self.volume_control()
                except ValueError:
                    pass  # Audio remains usable when firmware has no VUI reply.
        except asyncio.CancelledError:
            await transport.close()
            raise
        except Exception as exc:
            await transport.close()
            self.emit("connection_failed", error_type=type(exc).__name__)
        finally:
            self.connecting = False

    async def volume_control(self, level=None):
        transport = self.transport
        if not transport or not transport.connected or self.settings["mode"] != "go2":
            raise ValueError("请先连接 Go2，再调整机身音量")
        if level is not None and (type(level) is not int or not 0 <= level <= 10):
            raise ValueError("机身音量须为 0–10 的整数")
        if transport.volume_lock.locked():
            raise ValueError("正在确认音量，请稍候")
        self.emit("volume_requested", requested_volume=level, operation="read" if level is None else "set")
        try:
            actual = await (transport.get_volume() if level is None else transport.set_volume(level))
            if transport is not self.transport or not transport.connected:
                raise ValueError("连接已变化，请重新读取音量")
            self.emit("volume_confirmed", requested_volume=level, confirmed_volume=actual)
            return actual
        except Exception as exc:
            self.emit("volume_failed", requested_volume=level, error_type=type(exc).__name__)
            raise

    def _failed(self, reason, **fields):
        self.stop(reason)
        self.paused = True
        for source in self.sources.values():
            source.paused = True
        self.audible = False
        self.emit("output_failed", reason=reason, **fields)

    async def disconnect(self):
        self.stop("disconnect")
        if self.connect_task and not self.connect_task.done():
            self.connect_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.connect_task
        self.connect_task = None
        if self.transport:
            await self.transport.close()
        self.transport = None
        self.connecting, self.audible = False, False
        self.emit("transport_disconnected")

    def start_session(self, participant, order):
        if self.session:
            raise ValueError("请先结束当前参与者场次")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", participant or ""):
            raise ValueError("参与者仅使用 1–32 位英文、数字、下划线或短横线代号")
        if order not in {"ABC", "ACB", "BAC", "BCA", "CAB", "CBA"}:
            raise ValueError("条件顺序须是 A/B/C 的六种排列之一")
        if self.cache_progress is not None:
            raise ValueError("请等待固定话术预生成完成")
        if self.connecting or not self.transport or not self.transport.connected:
            raise ValueError("请先连接所选输出")
        self.stop("new_session")
        self.session = participant + "-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6]
        directory = self.runtime / "sessions" / self.session
        directory.mkdir(parents=True, exist_ok=False)
        self.logfile = directory / "events.jsonl"
        self.log_error = None
        self.memory = {c: {} for c in "ABC"}
        self.completed.clear()
        self.order = order
        self.condition = None
        self.set_paused(False)
        manifest = {"participant": participant, "session": self.session, "order": order,
            "voice": self.synth.voice, "rate": self.synth.rate,
            "voice_details": voice_info(self.synth.voice), "network": self.settings.get("network"),
            "robot_ip": self.settings.get("ip"),
            "output": self.settings["mode"], "script": self.config,
            "driver_commit": "e0abc5780761539eff89a382a79319e5cf6ad1f4",
            "hardware_verified": False}
        (directory / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        self.emit("session_started", order=order, participant=participant)
        self.select_condition(order[0])

    def select_condition(self, condition):
        if not self.session:
            raise ValueError("请先开始参与者场次")
        if condition not in {"A", "B", "C"}:
            raise ValueError("无效实验条件")
        if condition == self.condition:
            return
        remaining = [c for c in self.order if c not in self.completed]
        if not remaining or condition != remaining[0]:
            raise ValueError("请按所选顺序逐一完成条件")
        if self.condition is not None:
            raise ValueError("请先结束当前条件")
        self.stop("condition_change")
        self.condition, self.stage = condition, "desk"
        self.audible = False
        self.stage_started = time.monotonic()
        self.set_paused(False)
        self.emit("condition_started", routine="preserved", memory_entries=0)

    def finish_condition(self):
        if not self.condition:
            raise ValueError("没有正在进行的条件")
        self.stop("condition_end")
        self.emit("condition_ended")
        self.completed.add(self.condition)
        self.condition = None
        remaining = [c for c in self.order if c not in self.completed]
        if remaining:
            self.select_condition(remaining[0])

    def set_stage(self, stage):
        if not self.condition:
            raise ValueError("请先开始实验条件")
        if stage not in STAGES:
            raise ValueError("未知实验阶段")
        self.stop("stage_change")
        old_target = self.target()
        self.stage, self.stage_started = stage, time.monotonic()
        self.audible = False
        self.emit("stage_changed", target=self.target(), previous_target=old_target,
                  routine=self.routine(), memory_entries=len(self.memory[self.condition]))

    def stop(self, reason="operator"):
        self.epoch += 1
        task = self.pending
        if task and not task.done():
            task.cancel()
        self.pending, self.preparing = None, False
        for source in self.sources.values():
            source.stop(reason)
        if self.mic:
            stream, self.mic = self.mic, None
            with contextlib.suppress(Exception):
                stream.abort()
            with contextlib.suppress(Exception):
                stream.close()
        self.emit("stop_requested", reason=reason)

    def set_paused(self, paused):
        self.paused = bool(paused)
        if paused:
            self.stop("participant_pause")
        for source in self.sources.values():
            source.paused = self.paused
        self.emit("interaction_paused" if self.paused else "interaction_resumed")

    def _allow_speech(self):
        if self.log_error:
            raise ValueError("实验日志写入失败，请先检查磁盘后结束并重开场次")
        if not self.condition:
            raise ValueError("请先开始参与者场次和实验条件")
        if self.stage == "questionnaire":
            raise ValueError("问卷阶段保持静音")
        if self.paused:
            raise ValueError("互动已暂停；恢复后才能发声")
        if not self.transport or not self.transport.ready_for(self.target()):
            raise ValueError("当前阶段的输出未连接")
        if self.preparing or any(s.busy for s in self.sources.values()):
            raise ValueError("已有语音或麦克风正在使用；请先停止")

    def speak(self, payload):
        self._allow_speech()
        kind = payload.get("kind", "text")
        preset_id = None
        if kind == "preset":
            preset_id = payload.get("id")
            item = next((p for p in self.config["presets"] if p["id"] == preset_id), None)
            if item is None:
                raise ValueError("未知话术")
            text = item["text"]
        elif kind == "text":
            text = payload.get("text", "")
            if not isinstance(text, str) or not text.strip() or len(text) > 500:
                raise ValueError("请输入 1–500 个字符")
        elif kind == "file":
            text = ""
            if not re.fullmatch(r"[a-f0-9]{32}", payload.get("id", "")):
                raise ValueError("无效音频文件编号")
        elif kind == "tone":
            text = ""
        else:
            raise ValueError("未知语音类型")
        request = uuid.uuid4().hex
        token, target = self.epoch, self.target()
        self.preparing = True
        self.emit("speech_requested", request_id=request, kind=kind, preset_id=preset_id,
                  voice=self.synth.voice, voice_details=voice_info(self.synth.voice),
                  text_sha256=hashlib.sha256(text.encode()).hexdigest() if text else None,
                  target=target, routine=self.routine())
        self.pending = asyncio.create_task(self._prepare(payload, text, request, target, token))
        return request

    async def _prepare(self, payload, text, request, target, token):
        try:
            kind = payload.get("kind", "text")
            if kind == "tone":
                clip = test_tone()
            else:
                path = (self.runtime / "uploads" / (payload["id"] + ".audio") if kind == "file"
                        else await self.synth.synthesize(text))
                clip = await asyncio.to_thread(decode_audio, path)
            if token != self.epoch or self.paused:
                return
            if not self.transport or not self.transport.ready_for(target):
                raise ConnectionError("输出已断开")
            self.emit("speech_ready", request_id=request, pcm_sha256=clip.sha256,
                      duration_ms=round(clip.duration * 1000))
            self.sources[target].play(clip, request)
        except asyncio.CancelledError:
            self.emit("speech_preparation_cancelled", request_id=request)
            raise
        except Exception as exc:
            self.emit("speech_failed", request_id=request, error_type=type(exc).__name__)
        finally:
            if token == self.epoch:
                self.preparing, self.pending = False, None

    async def prepare_presets(self, voice=None, rate=None):
        if self.session:
            raise ValueError("请在场次开始前预生成话术")
        if self.cache_progress is not None:
            raise ValueError("正在预生成，请稍候")
        async with self.lock:
            await self.select_voice(voice if voice is not None else self.synth.voice,
                                    rate if rate is not None else self.synth.rate)
            self.cache_progress = {"done": 0, "total": len(self.config["presets"])}
            try:
                for item in self.config["presets"]:
                    await self.synth.synthesize(item["text"])
                    self.cache_progress["done"] += 1
                self.emit("preset_cache_ready", count=len(self.config["presets"]), voice=self.synth.voice)
            finally:
                self.cache_progress = None

    def memory_add(self, text, approved):
        if not self.condition or approved is not True:
            raise ValueError("只保存当前条件下参与者明确同意的内容")
        if not isinstance(text, str) or not text.strip() or len(text) > 500:
            raise ValueError("记忆须为 1–500 个字符")
        key = uuid.uuid4().hex
        self.memory[self.condition][key] = {"id": key, "text": text.strip()}
        self.emit("memory_approved", entry_id=key)
        return key

    def memory_delete(self, key):
        if not self.condition or key not in self.memory[self.condition]:
            raise ValueError("记忆不存在于当前条件")
        del self.memory[self.condition][key]
        self.emit("memory_deleted", entry_id=key)

    def marker(self, payload):
        if not self.condition:
            raise ValueError("请先开始实验条件")
        kind = payload.get("kind")
        if kind not in {"routine_trigger", "movement_started", "movement_completed", "heard", "not_heard", "recognition_check"}:
            raise ValueError("未知标记")
        self.emit("operator_marker", marker=kind, routine=self.routine(),
                  target=self.target(), note=str(payload.get("note", ""))[:200])
        if kind in {"heard", "not_heard"}:
            self.audible = kind == "heard"

    async def mic_start(self, device=None):
        self._allow_speech()
        import sounddevice as sd
        loop = asyncio.get_running_loop()
        source = self.sources[self.target()]
        token = self.epoch
        pending = bytearray()

        def feed(data):
            if token != self.epoch:
                return
            pending.extend(data)
            while len(pending) >= BLOCK:
                source.push_live(bytes(pending[:BLOCK]))
                del pending[:BLOCK]

        def callback(data, frames, timing, status):
            loop.call_soon_threadsafe(feed, bytes(data))
            if status:
                loop.call_soon_threadsafe(self.emit, "microphone_warning")

        stream = sd.RawInputStream(device=device, samplerate=RATE, channels=1,
            dtype="int16", blocksize=SAMPLES, callback=callback)
        try:
            stream.start()
        except BaseException:
            stream.close()
            raise
        source.live, source.request_id = True, uuid.uuid4().hex
        source.dropped = 0
        self.mic = stream
        self.mic_started = self.mic_heartbeat = time.monotonic()
        self.emit("microphone_started", request_id=source.request_id,
                  voice_deviation=True, recording_saved=False)

    def heartbeat(self):
        self.mic_heartbeat = time.monotonic()

    async def watchdog(self):
        while True:
            await asyncio.sleep(0.1)
            if self.mic and (time.monotonic() - self.mic_heartbeat > 1 or
                             time.monotonic() - self.mic_started > 60):
                self.stop("microphone_lease_expired")

    async def end_session(self):
        if not self.session:
            return
        self.stop("session_end")
        self.emit("session_ended", completed_conditions=sorted(self.completed))
        self.logfile = None
        self.session = self.condition = None
        self.memory = {c: {} for c in "ABC"}
        self.completed.clear()
        self.set_paused(False)

    async def close(self):
        await self.end_session()
        await self.disconnect()
        await self.synth.close()
