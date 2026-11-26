"""Explicitly selected offline/online voice, with cache and no voice fallback."""
import asyncio
import contextlib
import hashlib
import json
from pathlib import Path
import shutil
import sys
import sysconfig
import uuid
import wave

from .natural import VOICES, MODEL_SHA256, available, model_dir, voice_info
from .online import VOICES as ONLINE_VOICES, available as online_available


class Synthesizer:
    def __init__(self, root, voice="", rate=0, natural_model_dir=None):
        self.root = Path(root).resolve()
        self.voice, self.rate = voice, int(rate)
        self.process = None
        self.lock = asyncio.Lock()
        self.ps_script = Path(__file__).parent.parent / "scripts" / "speech.ps1"
        self.natural_dir = Path(natural_model_dir) if natural_model_dir is not None else model_dir()
        self.worker = None

    async def close(self):
        worker, self.worker = self.worker, None
        if worker is not None:
            if worker.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    worker.kill()
            await worker.communicate()  # Drain/close Windows pipe transports before loop shutdown.

    async def _neural(self, text, path):
        info = voice_info(self.voice)
        if not available(self.natural_dir):
            raise ValueError("本地自然中文模型未就绪，请运行 setup-natural-windows.cmd；不会切换到其他声音")
        kwargs = {}
        if sys.platform == "win32":
            import subprocess
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        try:
            if self.worker is None or self.worker.returncode is not None:
                # Windows venv's python.exe is a launcher that creates another
                # Python process. Killing only the launcher leaves inference
                # and inherited pipes alive. Start the actual interpreter and
                # explicitly supply this environment's trusted package path.
                executable = sys._base_executable if sys.platform == "win32" else sys.executable
                self.worker = await asyncio.create_subprocess_exec(
                    executable, "-I", "-S", "-X", "utf8", "-u", str(Path(__file__).with_name("neural_worker.py")),
                    str(self.natural_dir), sysconfig.get_path("purelib"), stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, **kwargs)
            self.worker.stdin.write((json.dumps({"text": text, "path": str(path),
                "sid": info["sid"], "speed": 1.0 + self.rate * 0.075}, ensure_ascii=False) + "\n").encode("utf-8"))
            await self.worker.stdin.drain()
            raw = await asyncio.wait_for(self.worker.stdout.readline(), timeout=60)
            if not raw or not json.loads(raw).get("ok"):
                raise RuntimeError("本地自然语音生成失败；声音没有切换，请检查模型安装")
        except BaseException:
            await self.close()  # Stop/timeout kills inference; no stale reply can finish later.
            raise

    async def _command(self, *args, payload=None):
        kwargs = {}
        if sys.platform == "win32":
            import subprocess
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        self.process = await asyncio.create_subprocess_exec(
            *args, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, **kwargs)
        try:
            out, err = await asyncio.wait_for(
                self.process.communicate(payload), timeout=45)
            if self.process.returncode:
                raise RuntimeError("离线语音生成失败：请检查所选中文语音包或使用录音文件")
            return out
        except BaseException:
            if self.process.returncode is None:
                self.process.kill()
                await self.process.wait()
            raise
        finally:
            self.process = None

    async def _online(self, text, wav):
        if not online_available():
            raise ValueError("联网语音依赖未安装，请更新安装；不会切换到其他声音")
        import edge_tts
        from .audio import decode_audio, RATE
        info = voice_info(self.voice)
        mp3 = wav.with_suffix(".mp3")
        try:
            request = edge_tts.Communicate(text, info["speaker"],
                rate=f"{self.rate * 5 + info['base_rate_percent']:+d}%",
                connect_timeout=8, receive_timeout=15)
            await asyncio.wait_for(request.save(str(mp3)), timeout=30)
            clip = await asyncio.to_thread(decode_audio, mp3)
            with wave.open(str(wav), "wb") as output:
                output.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
                output.writeframes(clip.pcm)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            raise RuntimeError("联网语音生成失败，请检查互联网；已缓存话术可离线播放，不会自动换声") from exc
        finally:
            mp3.unlink(missing_ok=True)

    async def voices(self):
        async with self.lock:
            natural = [{"name": name, "language": "zh-CN", "label": value["label"],
                        "engine": "kokoro-local"} for name, value in VOICES.items()] if available(self.natural_dir) else []
            online = [{"name": name, "language": "zh-CN", "label": label,
                       "engine": "microsoft-edge-online"} for name, label in ONLINE_VOICES.items()] if online_available() else []
            natural = online + natural
            if sys.platform == "win32":
                try:
                    raw = await self._command("powershell.exe", "-NoProfile", "-NonInteractive",
                        "-File", str(self.ps_script), payload=b'{"action":"voices"}')
                    return natural + json.loads(raw.decode("utf-8-sig"))
                except RuntimeError:
                    if natural:
                        return natural
                    raise
            if shutil.which("espeak-ng"):
                return natural + [{"name": "cmn", "language": "zh-CN", "label": "eSpeak NG 普通话"}]
            return natural

    async def synthesize(self, text):
        if not self.voice:
            raise ValueError("请先在连接设置中选择并固定中文声音")
        if not isinstance(text, str) or not text.strip() or len(text) > 500:
            raise ValueError("语音文字须为 1–500 个字符")
        info = voice_info(self.voice)
        async with self.lock:
            self.root.mkdir(parents=True, exist_ok=True)
            # Private runtime cache; never a filename derived directly from text.
            identity = [self.voice, self.rate, text]
            if info["engine"] == "kokoro-local":
                identity.append(MODEL_SHA256)
            elif info["engine"] == "microsoft-edge-online":
                identity.append(info)
            key = hashlib.sha256(json.dumps(identity,
                                           ensure_ascii=False).encode()).hexdigest()
            target = self.root / (key + ".wav")
            if target.exists():
                return target
            wav = self.root / ("pending-" + uuid.uuid4().hex + ".wav")
            try:
                if info["engine"] == "microsoft-edge-online":
                    await self._online(text, wav)
                elif info["engine"] == "kokoro-local":
                    await self._neural(text, wav)
                elif sys.platform == "win32":
                    payload = json.dumps({"action": "synthesize", "text": text,
                        "voice": self.voice, "rate": self.rate, "path": str(wav)},
                        ensure_ascii=False).encode("utf-8")
                    await self._command("powershell.exe", "-NoProfile", "-NonInteractive",
                        "-File", str(self.ps_script), payload=payload)
                elif shutil.which("espeak-ng"):
                    await self._command("espeak-ng", "-v", self.voice, "-s",
                        str(175 + self.rate * 10), "-w", str(wav), "--stdin",
                        payload=text.encode("utf-8"))
                else:
                    raise RuntimeError("未找到离线 TTS；Windows 需中文语音包，Linux 需 espeak-ng")
                # Decode before accepting a cache entry.
                from .audio import decode_audio
                await asyncio.to_thread(decode_audio, wav)
                wav.replace(target)
            finally:
                wav.unlink(missing_ok=True)
            return target
