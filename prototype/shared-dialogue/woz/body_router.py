"""Explicit preview/hardware routing, independently connected audio bodies."""
import asyncio
import contextlib
import json
from pathlib import Path

from .body_audio import Go2Audio, ReachyAudio, reachy_url
from .go2_link import Go2SpeakerWithLink, lan_hint
from .local_speaker import LocalSpeakerAudio, output_names
from .network import connection_profile, WIRED_IP


class BodyRouter:
    def __init__(self, runtime, factories=None):
        self.emit = lambda *a, **k: None
        self.real_factories = factories is None
        self.factories = factories or {"reachy": ReachyAudio, "go2": Go2Audio}
        self.body_modes = {b: "preview" for b in self.factories}
        self.speaker_factory = LocalSpeakerAudio  # Go2 voice on a chosen computer speaker
        self.linked_speaker_factory = Go2SpeakerWithLink  # same speaker + a motion-only dog link
        self.adapters, self.tasks = {}, {}
        self.states = {b: {"state": "disconnected", "error": None} for b in self.factories}
        self.config_path = Path(runtime) / "devices.private.json"
        self.configs = {"reachy": {"url": "http://127.0.0.1:8000", "audio_path": "usb"},
                        "go2": {"audio_path": "webrtc", "speaker": "", "network": "wired", "ip": WIRED_IP,
                                "key_file": "", "motion_link": False}}
        if self.config_path.exists():
            with contextlib.suppress(ValueError, OSError, TypeError):
                saved = json.loads(self.config_path.read_text(encoding="utf-8"))
                for body in self.factories:
                    if body in saved:
                        self.configs[body] = self.validate(body, saved[body])

    @property
    def mode(self):
        modes = set(self.body_modes.values())
        return next(iter(modes)) if len(modes) == 1 else "mixed"

    @mode.setter
    def mode(self, value):
        self.set_mode(value)

    def body_mode(self, body):
        return self.body_modes.get(body, "preview")

    def is_preview(self, body=None):
        if body is None:
            return all(m == "preview" for m in self.body_modes.values())
        return self.body_modes.get(body, "preview") == "preview"

    def set_mode(self, mode, body=None):
        if mode not in {"preview", "hardware"}:
            raise ValueError("请选择电脑排练或机器人机身")
        if body is None:
            targets = list(self.body_modes)
        else:
            if body not in self.factories:
                raise ValueError("请选择 Reachy 或 Go2")
            targets = [body]
        for key in targets:
            self.body_modes[key] = mode
            if mode == "preview" and self.states.get(key, {}).get("state") == "fault":
                self.states[key] = {"state": "disconnected", "error": None}

    def attach(self, emit):
        self.emit = emit

    def validate(self, body, values):
        if body not in self.factories or not isinstance(values, dict):
            raise ValueError("请选择有效的身体和连接参数")
        if body == "reachy":
            audio_path = values.get("audio_path", "usb")
            if audio_path not in {"usb", "daemon"}:
                raise ValueError("请选择 USB 音频或服务文件播放")
            return {"url": reachy_url(values.get("url", "http://127.0.0.1:8000")), "audio_path": audio_path}
        audio_path = values.get("audio_path", "webrtc")
        if audio_path not in {"webrtc", "speaker"}:
            raise ValueError("请选择 Go2 机身喇叭或本机音箱")
        speaker = values.get("speaker", "")
        if not isinstance(speaker, str) or len(speaker) > 200:
            raise ValueError("音箱名称无效")
        motion_link = values.get("motion_link", False)
        if type(motion_link) is not bool:
            raise ValueError("请明确选择是否同时连接 Go2 动作链路")
        if audio_path == "speaker":
            if not speaker.strip():
                raise ValueError("请先读取并选择 Go2 用的本机音箱")
            if motion_link:  # The dog is contacted for motion, so the address must be real.
                network, ip = connection_profile(values.get("network", "wired"), values.get("ip", ""))
            else:
                try:  # The dog is not contacted; keep the cable settings for switching back.
                    network, ip = connection_profile(values.get("network", "wired"), values.get("ip", ""))
                except ValueError:
                    network, ip = "wired", WIRED_IP
        else:
            network, ip = connection_profile(values.get("network", "wired"), values.get("ip", ""))
            motion_link = False  # the dog's own speaker path already is the motion link
        key_file = values.get("key_file", "")
        if not isinstance(key_file, str) or len(key_file) > 1024:
            raise ValueError("设备密钥文件路径无效")
        return {"audio_path": audio_path, "speaker": speaker.strip(), "network": network, "ip": ip,
                "key_file": key_file, "motion_link": motion_link}

    def go2_on_speaker(self):
        return self.configs.get("go2", {}).get("audio_path") == "speaker"

    def go2_motion_link(self):
        """True when the connected Go2 adapter carries a live WebRTC link for sport requests."""
        adapter = self.adapters.get("go2")
        transport = getattr(adapter, "transport", None) if adapter else None
        return bool(self.states.get("go2", {}).get("state") == "ready" and adapter and adapter.ready()
                    and transport is not None and getattr(transport, "connected", False))

    @staticmethod
    def outputs(sounddevice=None):
        if sounddevice is None:
            import sounddevice
        return output_names(sounddevice)

    def snapshot(self):
        result = {}
        for body, state in self.states.items():
            adapter = self.adapters.get(body)
            result[body] = {**state, "connected": bool(state['state']=='ready' and adapter and adapter.ready()),
                            "output_mode": self.body_mode(body),
                            "volume": getattr(adapter, "volume", None), "config": self.configs[body],
                            "volume_max": 100 if body == "reachy" else 10,
                            "output_device": getattr(adapter, "output_device", None)}
            if body == "go2":
                result[body]["motion_link"] = self.go2_motion_link()
        return result

    def ready(self, body):
        if self.is_preview(body):
            return body in self.factories
        adapter = self.adapters.get(body)
        return bool(self.states[body]['state']=='ready' and adapter and adapter.ready())

    async def connect(self, body, values):
        cfg = self.validate(body, values)
        if any(not task.done() for task in self.tasks.values()):
            raise ValueError("正在连接设备，请等待或点击停止取消")
        await self.disconnect(body)
        self.configs[body] = cfg
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(json.dumps(self.configs, ensure_ascii=False, indent=2), encoding="utf-8")
        self.states[body] = {"state": "connecting", "error": None}
        self.tasks[body] = asyncio.create_task(self._connect(body, cfg))
        self.emit("device_connecting", body=body)

    async def _connect(self, body, cfg):
        factory = self.factories[body]
        if self.real_factories and body == "reachy" and cfg.get("audio_path") == "usb":
            from .reachy_usb import ReachyUSBAudio
            factory = ReachyUSBAudio
        if body == "go2" and cfg.get("audio_path") == "speaker":
            factory = self.linked_speaker_factory if cfg.get("motion_link") else self.speaker_factory
        adapter = factory(lambda event, **fields: self._event(body, event, **fields))
        self.adapters[body] = adapter
        try:
            await asyncio.wait_for(adapter.connect(cfg), 42)
            self.states[body] = {"state": "ready", "error": None}
            self.emit("device_connected", body=body, hardware_audibility="not_measured")
        except asyncio.CancelledError:
            await adapter.close()
            self.states[body] = {"state": "disconnected", "error": None}
            raise
        except Exception as exc:
            await adapter.close()
            error = str(exc) if isinstance(exc, ValueError) else "设备连接失败，请检查 Control、网线／热点及设备占用"
            if body == "go2" and (cfg.get("audio_path") != "speaker" or cfg.get("motion_link")):
                hint = lan_hint(cfg.get("network"), cfg.get("ip"))
                if hint:
                    error += "。" + hint
            self.states[body] = {"state": "fault", "error": error}
            self.emit("device_connection_failed", body=body, error_type=type(exc).__name__)

    def _event(self, body, event, **fields):
        if event == "device_connection_lost":
            self.states[body] = {"state": "fault", "error": "设备连接已中断，请重新连接"}
        self.emit(event, body=body, **fields)

    async def stop(self):
        connecting = [task for task in self.tasks.values() if not task.done()]
        for task in connecting:
            task.cancel()
        if connecting:
            await asyncio.gather(*connecting, return_exceptions=True)
        results = await asyncio.gather(*(adapter.stop() for adapter in list(self.adapters.values())),
                                       return_exceptions=True)
        errors = [r for r in results if isinstance(r, BaseException)]
        if errors:
            raise ValueError("停止未确认：" + str(errors[0]))
        self.emit("device_sources_stopped", completion_basis="adapter_acknowledgements",
                  hardware_tail="not_measured")
        return True

    async def disconnect(self, body):
        if body not in self.factories:
            raise ValueError("未知身体")
        task = self.tasks.pop(body, None)
        if task and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        adapter = self.adapters.pop(body, None)
        if adapter:
            await adapter.close()
        self.states[body] = {"state": "disconnected", "error": None}
        self.emit("device_disconnected", body=body)

    async def play(self, body, path, request):
        if self.body_mode(body) != "hardware" or not self.ready(body):
            raise ValueError("目标机身音频未连接；不会改从电脑播放")
        await self.adapters[body].play(path, request)

    async def volume(self, body, level=None):
        adapter = self.adapters.get(body)
        if not adapter or not adapter.ready():
            raise ValueError("请先连接该身体")
        maximum = 100 if body == "reachy" else 10
        if level is not None and (type(level) is not int or not 0 <= level <= maximum):
            raise ValueError("音量须为 0–" + str(maximum) + " 的整数")
        actual = await adapter.volume_control(level)
        self.emit("device_volume_confirmed", body=body, volume=actual, requested_volume=level,
                  daemon_test_tone=body == "reachy" and level is not None)
        return actual

    async def close(self):
        for body in list(self.factories):
            await self.disconnect(body)
