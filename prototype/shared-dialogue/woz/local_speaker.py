"""Go2 voice from an explicitly chosen computer speaker, e.g. a Bluetooth speaker on the dog.

No robot connection and no motion: the dog is driven by its own remote. The
operator picks the device by name; the Reachy USB speaker is never offered.
"""
import asyncio
from array import array
import contextlib
import threading

from .audio import RATE, SAMPLES, decode_audio
from .stream_source import StreamablePCM

REACHY_OUTPUT = "reachy mini audio"
PREFERRED_HOSTS = ("CORE AUDIO", "WASAPI")


def output_devices(sd):
    rows = []
    for index, device in enumerate(sd.query_devices()):
        name = str(device["name"])
        if device["max_output_channels"] >= 1 and REACHY_OUTPUT not in name.lower():
            host = sd.query_hostapis(device["hostapi"])["name"]
            rows.append({"index": index, "name": name, "hostapi": host,
                         "channels": min(2, int(device["max_output_channels"]))})
    return rows


def output_names(sd):
    seen = []
    for row in output_devices(sd):
        if row["name"] not in seen:
            seen.append(row["name"])
    return seen


def default_speaker_name(sd):
    """The system default output, for computer-rehearsal realtime calls."""
    try:
        device = sd.query_devices(kind="output")
    except Exception as exc:
        raise ValueError("读不到 Mac 的默认输出设备") from exc
    name = str(device["name"])
    if REACHY_OUTPUT in name.lower():
        raise ValueError("Mac 的默认输出是 Reachy 的 USB 声卡；电脑排练请先把系统输出改成别的扬声器。"
                         "要让 Mini 出声，请在“设备”页连接 Reachy（USB 声卡），再把输出方式改为“机器人机身”")
    return name


def select_speaker(sd, wanted):
    if not isinstance(wanted, str) or not wanted.strip():
        raise ValueError("请先读取并选择 Go2 用的本机音箱")
    wanted = wanted.strip()
    rows = output_devices(sd)
    matches = ([row for row in rows if row["name"] == wanted]
               or [row for row in rows if wanted.lower() in row["name"].lower()])
    if not matches:
        raise ValueError("没有找到音箱“" + wanted + "”，请确认蓝牙已连上 Mac，再点“读取本机输出设备”")
    if len({row["name"] for row in matches}) != 1:
        raise ValueError("有多个输出设备匹配“" + wanted + "”，请从列表里选完整名称")
    rank = lambda row: 0 if any(key in row["hostapi"].upper() for key in PREFERRED_HOSTS) else 1
    best = [row for row in matches if rank(row) == min(rank(r) for r in matches)]
    if len(best) != 1:
        raise ValueError("同名的输出设备不止一个，请只连接本轮使用的音箱")
    return best[0]


class LocalSpeakerAudio:
    """Same adapter shape as the robot audio paths; plays the shared voice on a chosen speaker."""

    transport = None  # No robot link: Go2 motion stays on the handheld remote.

    def __init__(self, emit, sounddevice=None):
        self.emit = emit
        self.sd = sounddevice
        self.source = StreamablePCM(self._source_event)
        self.guard = threading.Lock()
        self.connected, self.touched = False, False
        self.generation, self.request = 0, None
        self.stream, self.loop = None, None
        self.output_device, self.volume = None, None
        self.channels = 2

    def _source_event(self, event, **fields):
        mapped = {"speech_source_started": "device_audio_started",
                  "speech_source_completed": "device_audio_source_completed"}
        if event in mapped:
            self.loop.call_soon_threadsafe(self._deliver, mapped[event], fields)

    def _deliver(self, event, fields):
        if self.connected and fields.get("request_id") == self.request:
            self.emit(event, completion_basis="speaker_source_clock", **fields)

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
                outdata[:] = array("h", (s for value in mono for s in (value, value))).tobytes()
        except Exception:
            self.loop.call_soon_threadsafe(self._failed)
            raise self.sd.CallbackAbort

    def _failed(self):
        self.connected = False
        self.generation += 1
        self.emit("device_connection_lost", reason="local_speaker_unavailable")

    async def connect(self, settings):
        if self.sd is None:
            import sounddevice
            self.sd = sounddevice
        self.loop = asyncio.get_running_loop()
        self.output_device = await asyncio.to_thread(select_speaker, self.sd, settings.get("speaker", ""))
        self.channels = self.output_device["channels"]
        extra = {}
        if "WASAPI" in self.output_device["hostapi"].upper() and hasattr(self.sd, "WasapiSettings"):
            extra["extra_settings"] = self.sd.WasapiSettings(auto_convert=True)
        # Bluetooth links buffer anyway; a larger host buffer avoids crackle.
        self.stream = self.sd.RawOutputStream(
            device=self.output_device["index"], samplerate=RATE, channels=self.channels, dtype="int16",
            blocksize=SAMPLES, latency="high", callback=self._callback, **extra)
        self.stream.start()
        self.connected = True
        self.emit("device_output_selected", output_device=self.output_device, audio_path="speaker")

    def ready(self):
        return bool(self.connected and self.stream and self.stream.active)

    async def play(self, path, request):
        generation = self.generation
        clip = await asyncio.to_thread(decode_audio, path)
        if generation != self.generation or not self.ready():
            raise ValueError("本机音箱输出已改变，已取消旧语音")
        with self.guard:
            self.request, self.touched = request, True
            self.source.play(clip, request)
        self.emit("device_audio_accepted", request_id=request, completion_basis="speaker_source_queued",
                  hardware_audibility="not_measured", duration_s=round(clip.duration, 3),
                  audio_path="speaker", output_device=self.output_device)

    async def stop(self):
        self.generation += 1
        with self.guard:
            self.source.stop("operator")
            self.request, self.touched = None, False
        if self.stream and self.connected:
            self.stream.abort()
            self.stream.start()
        return {"completion_basis": "speaker_stream_flushed", "device_feedback": False}

    async def volume_control(self, level=None):
        raise ValueError("本机音箱的音量请在音箱上或 Mac 的声音设置里调")

    async def close(self):
        self.connected = False
        with self.guard:
            self.source.stop("close")
            self.request, self.touched = None, False
        if self.stream:
            with contextlib.suppress(Exception):
                self.stream.abort()
                self.stream.close()
            self.stream = None
