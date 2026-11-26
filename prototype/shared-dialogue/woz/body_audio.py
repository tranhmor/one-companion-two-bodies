"""Workshop audio adapters. No motor, posture or daemon-start endpoints."""
import asyncio
import contextlib
import json
from pathlib import Path
import time
from urllib.parse import urlparse

import aiohttp

from .audio import PCMSource, decode_audio
from .network import connection_profile
from .transport import Transport
from .stream_source import StreamablePCM


def reachy_url(value):
    if not isinstance(value, str):
        raise ValueError("Reachy 地址无效")
    parsed = urlparse(value)
    if (parsed.scheme not in {"http", "https"} or parsed.hostname not in {"127.0.0.1", "localhost"}
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.path not in {"", "/"}):
        raise ValueError("USB Lite 请填写本机 Reachy 服务地址，例如 http://127.0.0.1:8000")
    try:
        parsed.port
    except ValueError:
        raise ValueError("Reachy 服务端口无效") from None
    return value.rstrip("/")


class Go2OnlyTransport(Transport):
    async def _local(self):
        # Dog-only output must not also open the computer's default speaker.
        return


class Go2Audio:
    def __init__(self, emit, transport_factory=Go2OnlyTransport):
        self.emit = emit
        self.transport_factory = transport_factory
        self.transport = None
        self.connected, self.touched = False, False
        self.generation = 0
        self.request = None
        self.volume = None
        self.sources = {name: StreamablePCM(self._source_event if name == "dog" else lambda *a, **k: None)
                        for name in ("local", "dog")}

    def _source_event(self, event, **fields):
        if fields.get("request_id") != self.request:
            return
        mapped = {"speech_source_started": "device_audio_started",
                  "speech_source_completed": "device_audio_source_completed"}
        if event in mapped:
            self.emit(mapped[event], completion_basis="source_clock", **fields)

    def _failed(self, reason, **fields):
        self.connected = False
        self.generation += 1
        self.sources["dog"].stop("connection_lost")
        self.emit("device_connection_lost", reason=reason, **fields)

    async def connect(self, settings):
        network, ip = connection_profile(settings.get("network", "wired"), settings.get("ip", ""))
        self.transport = self.transport_factory(self.sources, lambda: "dog", lambda *a, **k: None, self._failed)
        await self.transport.connect({"mode": "go2", "network": network, "ip": ip,
                                      "key_file": settings.get("key_file", ""), "megaphone": False})
        self.connected = self.transport.connected
        if not self.connected:
            raise ValueError("Go2 音频通道未就绪")
        with contextlib.suppress(Exception):
            self.volume = await self.transport.get_volume()

    def ready(self):
        return bool(self.connected and self.transport and self.transport.connected)

    async def play(self, path, request):
        generation = self.generation
        clip = await asyncio.to_thread(decode_audio, path)
        if generation != self.generation or not self.ready():
            raise ValueError("Go2 连接已改变，已取消旧语音")
        self.request, self.touched = request, True
        self.sources["dog"].play(clip, request)
        self.emit("device_audio_accepted", request_id=request, completion_basis="source_queued",
                  hardware_audibility="not_measured", duration_s=round(clip.duration, 3))

    async def stop(self):
        self.generation += 1
        touched = self.touched
        self.sources["dog"].stop("operator")
        self.request, self.touched = None, False
        if touched and not self.ready():
            raise ValueError("Go2 已失联，音频源已清空，无法确认设备端停止")
        return {"completion_basis": "source_flushed", "device_feedback": False}

    async def volume_control(self, level=None):
        if not self.ready():
            raise ValueError("请先连接 Go2")
        self.volume = await (self.transport.get_volume() if level is None else self.transport.set_volume(level))
        return self.volume

    async def close(self):
        with contextlib.suppress(Exception):
            await self.stop()
        self.connected = False
        if self.transport:
            await self.transport.close()
        self.transport = None


class ReachyAudio:
    def __init__(self, emit):
        self.emit = emit
        self.url = "http://127.0.0.1:8000"
        self.connected, self.touched = False, False
        self.generation = 0
        self.inflight = None
        self.monitor = None
        self.timer = None
        self.volume = None
        self.request = None

    async def _request(self, method, route, payload=None, timeout=3):
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout, connect=1),
                                             trust_env=False) as client:
                async with client.request(method, self.url + route, json=payload,
                                          allow_redirects=False) as response:
                    if response.status != 200:
                        raise ValueError("Reachy 服务返回 HTTP " + str(response.status))
                    raw = bytearray()
                    async for chunk in response.content.iter_chunked(16384):
                        raw.extend(chunk)
                        if len(raw) > 256 * 1024:
                            raise ValueError("Reachy 状态响应过大")
                    result = json.loads(raw)
                    if not isinstance(result, dict):
                        raise ValueError("Reachy 返回的状态无效")
                    return result
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise ValueError("Reachy 本机服务未响应，请在 Control 中连接 USB／Lite") from exc
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ValueError("Reachy 本机服务返回了无效状态") from exc

    async def health(self):
        state = await self._request("GET", "/api/daemon/status")
        backend = state.get("backend_status") or {}
        if (state.get("state") != "running" or backend.get("error") or state.get("error")
                or state.get("simulation_enabled") or state.get("mockup_sim_enabled")):
            raise ValueError("Reachy 实机后端未就绪，请先在 Control 中连接 USB／Lite")
        media = await self._request("GET", "/api/media/status")
        if media.get("available") is not True or media.get("released") or media.get("no_media"):
            raise ValueError("Reachy 音频未就绪，请检查 Control 的媒体服务")

    async def connect(self, settings):
        self.url = reachy_url(settings.get("url", self.url))
        await self.health()
        # v1.8.0 get_status() leaves its ready/last_alive snapshot stale.
        # The media route checks the real backend Event; use an actual stop
        # acknowledgement, with no playback or motor command, to establish it.
        stopped = await self._request("POST", "/api/media/stop_sound", {})
        if stopped.get("status") != "ok":
            raise ValueError("Reachy 媒体接口未就绪")
        self.connected = True
        with contextlib.suppress(Exception):
            await self.volume_control()
        self.monitor = asyncio.create_task(self._watch())

    async def _watch(self):
        try:
            while self.connected:
                await asyncio.sleep(2)
                if not self.inflight or self.inflight.done():
                    await self.health()
        except asyncio.CancelledError:
            raise
        except Exception:
            self.connected = False
            self.generation += 1
            self.emit("device_connection_lost", reason="reachy_service_unavailable")

    def ready(self):
        return self.connected

    async def _estimate_end(self, request, duration, generation):
        await asyncio.sleep(duration)
        if self.generation == generation and self.request == request:
            self.emit("device_audio_estimated_completed", request_id=request,
                      completion_basis="duration_estimate", hardware_audibility="not_measured")

    async def play(self, path, request):
        generation = self.generation
        clip = await asyncio.to_thread(decode_audio, path)
        if generation != self.generation or not self.ready():
            raise ValueError("Reachy 连接已改变，已取消旧语音")
        if self.inflight and not self.inflight.done():
            raise ValueError("Reachy 上一次播放尚未确认，请先停止")
        self.request, self.touched = request, True
        self.inflight = asyncio.create_task(self._request("POST", "/api/media/play_sound",
                                                        {"file": str(Path(path).resolve())}, timeout=15))
        # Keep the POST tracked after caller cancellation: stop waits for its
        # acknowledgement before sending stop_sound, avoiding a late play.
        result = await asyncio.shield(self.inflight)
        if result.get("status") != "ok":
            raise ValueError("Reachy 未确认音频请求")
        if generation != self.generation:
            raise ValueError("Reachy 播放请求已失效")
        self.emit("device_audio_accepted", request_id=request, completion_basis="daemon_acknowledged",
                  hardware_audibility="not_measured", duration_s=round(clip.duration, 3))
        self.timer = asyncio.create_task(self._estimate_end(request, clip.duration, generation))

    async def stop(self):
        self.generation += 1
        if self.timer:
            self.timer.cancel()
            await asyncio.gather(self.timer, return_exceptions=True)
            self.timer = None
        uncertain = False
        if self.inflight:
            try:
                await asyncio.wait_for(asyncio.shield(self.inflight), 16)
            except Exception:
                uncertain = True
            if self.inflight.done():
                self.inflight = None
        if self.touched:
            result = await self._request("POST", "/api/media/stop_sound", {})
            if result.get("status") != "ok":
                raise ValueError("Reachy 未确认停止")
            self.touched, self.request = False, None
        if uncertain:
            raise ValueError("Reachy 上一播放结果不明；停止已请求，请现场确认静音后重新连接")
        return {"completion_basis": "daemon_stop_acknowledged", "device_feedback": False}

    async def volume_control(self, level=None):
        if not self.ready():
            raise ValueError("请先连接 Reachy")
        if level is not None:
            # Installed daemon plays its own short test sound when setting volume.
            self.touched = True
            result = await self._request("POST", "/api/volume/set", {"volume": level})
            if result.get("volume") != level:
                raise ValueError("Reachy 未确认音量设置")
        result = await self._request("GET", "/api/volume/current")
        actual = result.get("volume")
        if type(actual) is not int or not 0 <= actual <= 100:
            raise ValueError("Reachy 返回的音量无效")
        self.volume = actual
        if level is not None and actual != level:
            raise ValueError("Reachy 音量读回与请求不同，请重新读取")
        return actual

    async def close(self):
        self.connected = False
        if self.monitor:
            self.monitor.cancel()
            await asyncio.gather(self.monitor, return_exceptions=True)
            self.monitor = None
        with contextlib.suppress(Exception):
            await self.stop()
