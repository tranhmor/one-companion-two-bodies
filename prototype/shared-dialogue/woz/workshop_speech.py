"""Explicit workshop TTS choice, shared across model and WoZ replies."""
import asyncio
import hashlib
import json
from pathlib import Path
import uuid
import wave

from .audio import decode_audio, RATE
from .providers import qwen_tts_endpoint
from .speech import Synthesizer


class WorkshopSpeech:
    def __init__(self, root, providers):
        self.root = Path(root)
        self.providers = providers
        self.edge = Synthesizer(self.root, "edge:zh-CN-XiaoxiaoNeural", 0)
        self.lock = asyncio.Lock()
        self.last_receipt = {}

    def profile(self):
        cfg = self.providers.settings.load()
        if cfg["tts_engine"] == "qwen":
            return {"id": "qwen:" + cfg["qwen_tts_model"] + ":" + cfg["qwen_tts_voice"],
                    "label": "千问 · " + cfg["qwen_tts_voice"], "engine": "qwen"}
        return {"id": "edge:zh-CN-XiaoxiaoNeural", "label": "晓晓", "engine": "edge"}

    async def synthesize(self, text):
        if not isinstance(text, str) or not text.strip() or len(text) > 500:
            raise ValueError("语音文字须为 1–500 个字符")
        cfg = self.providers.settings.load()
        async with self.lock:
            if cfg["tts_engine"] == "edge":
                path = await self.edge.synthesize(text)
                self.last_receipt = {"engine": "edge", "voice": "edge:zh-CN-XiaoxiaoNeural"}
                return path
            self.root.mkdir(parents=True, exist_ok=True)
            identity = ["qwen-wav-v1", qwen_tts_endpoint(cfg), cfg["qwen_tts_model"],
                        cfg["qwen_tts_voice"], "Auto", text]
            key = hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()
            target = self.root / (key + ".wav")
            self.last_receipt = {"engine": "qwen", "voice": self.profile()["id"], "cache_hit": target.is_file()}
            if target.is_file():
                return target
            pending = self.root / ("pending-" + uuid.uuid4().hex)
            raw, wav = pending.with_suffix(".audio"), pending.with_suffix(".wav")
            try:
                result = await self.providers.synthesize(text, cfg)
                raw.write_bytes(result["audio"])
                clip = await asyncio.to_thread(decode_audio, raw)
                with wave.open(str(wav), "wb") as output:
                    output.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
                    output.writeframes(clip.pcm)
                wav.replace(target)
                self.last_receipt.update(provider_request_id=result.get("provider_request_id"),
                                         model=result.get("model"), characters=result.get("characters"))
            finally:
                raw.unlink(missing_ok=True)
                wav.unlink(missing_ok=True)
            return target

    async def close(self):
        await self.edge.close()
