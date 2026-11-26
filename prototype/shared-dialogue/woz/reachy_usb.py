"""Explicit Reachy Mini USB speaker; never use the default audio output."""
import asyncio
from array import array
import contextlib
import threading

from .audio import PCMSource, RATE, SAMPLES, decode_audio
from .body_audio import ReachyAudio, reachy_url
from .stream_source import StreamablePCM


PREFERRED_HOSTS = ("WASAPI", "CORE AUDIO")  # Windows: WASAPI; macOS: the only host API


def select_reachy_output(sd):
    matches = []
    for index, device in enumerate(sd.query_devices()):
        channels = int(device["max_output_channels"])
        if channels >= 1 and "reachy mini audio" in str(device["name"]).lower():
            host = sd.query_hostapis(device["hostapi"])["name"]
            preferred = any(key in host.upper() for key in PREFERRED_HOSTS)
            # macOS can report the card as mono; play mono there instead of refusing it.
            matches.append((0 if preferred else 1, index, device["name"], host, min(2, channels)))
    if not matches:
        raise ValueError("未找到 Reachy Mini Audio 的 USB 扬声器，请检查 USB 和电源")
    priority = min(row[0] for row in matches)
    best = [row for row in matches if row[0] == priority]
    if len(best) != 1:
        raise ValueError("存在多个 Reachy 音频输出，请只连接本轮使用的设备")
    _, index, name, host, channels = best[0]
    return {"index": index, "name": name, "hostapi": host, "channels": channels}


class ReachyUSBAudio:
    def __init__(self, emit, sounddevice=None):
        self.emit = emit
        self.sd = sounddevice
        self.control = ReachyAudio(lambda *a, **k: None)
        self.source = StreamablePCM(self._source_event)
        self.guard = threading.Lock()
        self.connected, self.touched = False, False
        self.generation, self.request = 0, None
        self.stream, self.loop = None, None
        self.output_device, self.volume = None, None
        self.uses_core_audio = False
        self.channels = 2

    def _source_event(self, event, **fields):
        mapped = {"speech_source_started": "device_audio_started",
                  "speech_source_completed": "device_audio_source_completed"}
        if event in mapped:
            self.loop.call_soon_threadsafe(self._deliver, mapped[event], fields)

    def _deliver(self, event, fields):
        if self.connected and fields.get("request_id") == self.request:
            self.emit(event, completion_basis="usb_source_clock", **fields)

    def _callback(self, outdata, frames, timing, status):
        try:
            if frames != SAMPLES:
                raise ValueError("Unexpected audio block size")
            with self.guard:
                block = self.source.render()
            mono = array("h", block)
            if self.channels == 1:
                outdata[:] = mono.tobytes()
            else:
                outdata[:] = array("h", (sample for value in mono for sample in (value, value))).tobytes()
        except Exception:
            self.loop.call_soon_threadsafe(self._failed)
            raise self.sd.CallbackAbort

    def _failed(self):
        self.connected = False
        self.generation += 1
        self.emit("device_connection_lost", reason="reachy_usb_audio_unavailable")

    async def connect(self, settings):
        if self.sd is None:
            import sounddevice
            self.sd = sounddevice
        self.loop = asyncio.get_running_loop()
        self.output_device = await asyncio.to_thread(select_reachy_output, self.sd)
        hostapi = self.output_device["hostapi"].upper()
        self.uses_core_audio = "CORE AUDIO" in hostapi
        self.channels = self.output_device.get("channels", 2)
        self.control.url = reachy_url(settings.get("url", "http://127.0.0.1:8000"))
        settings_extra = {}
        if "WASAPI" in hostapi and hasattr(self.sd, "WasapiSettings"):
            # Reachy USB is natively 16 kHz on this Windows host. Ask the
            # shared audio engine to convert our common 48 kHz PCM stream.
            settings_extra["extra_settings"] = self.sd.WasapiSettings(auto_convert=True)
        # WASAPI must open/start on the thread that initialized PortAudio on
        # this Windows host; executor workers fail even with valid formats.
        self.stream = self.sd.RawOutputStream(
            device=self.output_device["index"], samplerate=RATE, channels=self.channels, dtype="int16",
            blocksize=SAMPLES, latency="low", callback=self._callback, **settings_extra)
        self.stream.start()
        self.connected = True
        self.control.connected = True  # Volume is an optional, independently checked HTTP operation.
        with contextlib.suppress(Exception):
            self.volume = await self.control.volume_control()
        self.emit("device_output_selected", output_device=self.output_device, audio_path="usb")

    def ready(self):
        return bool(self.connected and self.stream and self.stream.active)

    async def play(self, path, request):
        generation = self.generation
        clip = await asyncio.to_thread(decode_audio, path)
        if generation != self.generation or not self.ready():
            raise ValueError("Reachy USB 音频已改变，已取消旧语音")
        with self.guard:
            self.request, self.touched = request, True
            self.source.play(clip, request)
        self.emit("device_audio_accepted", request_id=request, completion_basis="explicit_usb_source_queued",
                  hardware_audibility="not_measured", duration_s=round(clip.duration, 3),
                  audio_path="usb", output_device=self.output_device)

    async def stop(self):
        self.generation += 1
        with self.guard:
            self.source.stop("operator")
            self.request, self.touched = None, False
        # Core Audio can block in AudioDeviceStop. Keep the stream open and
        # let the callback feed silence after clearing the queued speech.
        if self.stream and self.connected and not self.uses_core_audio:
            self.stream.abort()
            self.stream.start()
        if self.control.touched:
            await self.control.stop()
        return {"completion_basis": "usb_source_flushed" if self.uses_core_audio else "usb_stream_flushed",
                "device_feedback": False}

    async def volume_control(self, level=None):
        self.volume = await self.control.volume_control(level)
        return self.volume

    async def close(self):
        self.connected = False
        with self.guard:
            self.source.stop("close")
            self.request, self.touched = None, False
        if self.stream:
            with contextlib.suppress(Exception):
                if self.uses_core_audio:
                    await asyncio.to_thread(self.stream.close)
                else:
                    self.stream.abort()
                    self.stream.close()
            self.stream = None
        await self.control.close()
