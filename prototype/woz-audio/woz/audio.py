"""A continuously clocked, interruptible 48 kHz PCM source.

Idle, paused, and stopped output is silence. No utterance queue: an accidental
double click must not cause a delayed reply during another experimental phase.
"""
import asyncio
from dataclasses import dataclass
from fractions import Fraction
import hashlib
import math
from pathlib import Path
import time

RATE = 48000
SAMPLES = 960
BLOCK = SAMPLES * 2
SILENCE = bytes(BLOCK)


@dataclass(frozen=True)
class Clip:
    pcm: bytes
    sha256: str

    @property
    def duration(self):
        return len(self.pcm) / (RATE * 2)


def decode_audio(path, max_seconds=120):
    import av
    source = Path(path)
    if source.stat().st_size > 32 * 1024 * 1024:
        raise ValueError("音频文件不得超过 32 MB")
    pcm = bytearray()
    resampler = av.AudioResampler(format="s16", layout="mono", rate=RATE)
    with av.open(str(source)) as container:
        if not container.streams.audio:
            raise ValueError("文件没有音轨")
        for frame in container.decode(audio=0):
            for output in resampler.resample(frame):
                pcm.extend(bytes(output.planes[0])[:output.samples * 2])
            if len(pcm) > RATE * 2 * max_seconds:
                raise ValueError("单条语音不得超过 120 秒")
        for output in resampler.resample(None):
            pcm.extend(bytes(output.planes[0])[:output.samples * 2])
    if not pcm or len(pcm) > RATE * 2 * max_seconds:
        raise ValueError("音频为空或超出时长限制")
    return Clip(bytes(pcm), hashlib.sha256(pcm).hexdigest())


class PCMSource:
    def __init__(self, emit):
        self.emit = emit
        self.clip = None
        self.cursor = 0
        self.request_id = None
        self.started = False
        self.paused = False
        self.live = False
        self.live_queue = []
        self.dropped = 0

    @property
    def busy(self):
        return self.clip is not None or self.live

    def play(self, clip, request_id):
        if self.busy:
            raise ValueError("已有语音正在播放；请先停止")
        self.clip, self.request_id = clip, request_id
        self.cursor, self.started = 0, False

    def stop(self, reason="operator"):
        if self.busy:
            self.emit("speech_stopped", request_id=self.request_id, reason=reason,
                      sent_ms=round(self.cursor / 96), dropped_blocks=self.dropped)
        self.clip, self.request_id = None, None
        self.cursor, self.started, self.live = 0, False, False
        self.live_queue.clear()

    def push_live(self, block):
        if not self.live or self.paused:
            return
        if len(block) != BLOCK:
            raise ValueError("麦克风音频块必须是 20 ms / 48 kHz / 单声道 PCM16")
        if len(self.live_queue) >= 5:
            self.live_queue.pop(0)
            self.dropped += 1
        self.live_queue.append(block)

    def render(self):
        if self.paused or not self.busy:
            return SILENCE
        if self.live:
            if not self.live_queue:
                return SILENCE
            block = self.live_queue.pop(0)
        else:
            block = self.clip.pcm[self.cursor:self.cursor + BLOCK]
        if not self.started:
            self.started = True
            self.emit("speech_source_started", request_id=self.request_id,
                      hardware_audibility="not_measured")
        self.cursor += len(block)
        result = block.ljust(BLOCK, b"\0")
        if not self.live and self.cursor >= len(self.clip.pcm):
            self.emit("speech_source_completed", request_id=self.request_id,
                      sent_ms=round(self.cursor / 96), hardware_audibility="not_measured")
            self.clip, self.request_id = None, None
        return result


def make_track(source):
    from aiortc import AudioStreamTrack
    from aiortc.mediastreams import MediaStreamError
    from av import AudioFrame

    class ContinuousTrack(AudioStreamTrack):
        def __init__(self):
            super().__init__()
            self.pts = 0
            self.deadline = None

        async def recv(self):
            if self.readyState != "live":
                raise MediaStreamError
            now = time.monotonic()
            if self.deadline is None:
                self.deadline = now
            # Do not burst stale audio after an event-loop stall.
            if now - self.deadline > 0.1:
                self.deadline = now
            await asyncio.sleep(max(0, self.deadline - now))
            if self.readyState != "live":
                raise MediaStreamError
            self.deadline += 0.02
            frame = AudioFrame(format="s16", layout="mono", samples=SAMPLES)
            frame.planes[0].update(source.render())
            frame.sample_rate = RATE
            frame.pts, frame.time_base = self.pts, Fraction(1, RATE)
            self.pts += SAMPLES
            return frame

    return ContinuousTrack()


def test_tone(seconds=0.5):
    import struct
    pcm = b"".join(struct.pack("<h", int(2000 * math.sin(2 * math.pi * 440 * i / RATE)))
                   for i in range(int(seconds * RATE)))
    return Clip(pcm, hashlib.sha256(pcm).hexdigest())
