"""PCMSource that can also play an incrementally fed stream (realtime replies).

Clip playback is unchanged. A stream is fed 48 kHz mono PCM16 as it arrives and
plays until the producer marks its end and the buffer drains. Underruns render
silence instead of ending the stream, so a slow network only adds a gap.
"""
from .audio import BLOCK, RATE, SILENCE, PCMSource

MAX_BUFFER = RATE * 2 * 120  # two minutes of queued speech is far beyond any reply


class StreamablePCM(PCMSource):
    def __init__(self, emit):
        super().__init__(emit)
        self.stream = bytearray()
        self.streaming = False
        self.stream_ended = False

    @property
    def busy(self):
        return super().busy or self.streaming

    @property
    def queued_seconds(self):
        return len(self.stream) / (RATE * 2)

    def begin_stream(self, request_id):
        if self.busy:
            raise ValueError("该身体已有语音正在播放；请先停止")
        self.stream.clear()
        self.streaming, self.stream_ended = True, False
        self.request_id, self.cursor, self.started = request_id, 0, False

    def feed(self, pcm):
        if not self.streaming or self.stream_ended:
            return False
        if len(self.stream) + len(pcm) > MAX_BUFFER:
            raise ValueError("实时回复音频积压过多，已停止")
        self.stream.extend(pcm)
        return True

    def end_stream(self):
        if self.streaming:
            self.stream_ended = True

    def stop(self, reason="operator"):
        super().stop(reason)
        self.stream.clear()
        self.streaming, self.stream_ended = False, False

    def render(self):
        if not self.streaming:
            return super().render()
        if self.paused:
            return SILENCE
        if len(self.stream) < BLOCK and not (self.stream_ended and self.stream):
            if self.stream_ended:
                self._finish_stream()
            return SILENCE  # underrun: keep the clock, wait for more audio
        block = bytes(self.stream[:BLOCK])
        del self.stream[:BLOCK]
        if not self.started:
            self.started = True
            self.emit("speech_source_started", request_id=self.request_id,
                      hardware_audibility="not_measured")
        self.cursor += len(block)
        if self.stream_ended and not self.stream:
            self._finish_stream()
        return block.ljust(BLOCK, b"\0")

    def _finish_stream(self):
        self.emit("speech_source_completed", request_id=self.request_id,
                  sent_ms=round(self.cursor / 96), hardware_audibility="not_measured")
        self.streaming, self.stream_ended, self.request_id = False, False, None
