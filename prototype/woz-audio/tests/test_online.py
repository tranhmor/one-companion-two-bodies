import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
import wave

from woz.audio import test_tone, decode_audio
from woz.controller import Controller
from woz.online import available, voice_info
from woz.speech import Synthesizer

ROOT = Path(__file__).resolve().parents[1]


async def save_fixture(path):
    with wave.open(str(path), "wb") as output:
        output.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
        output.writeframes(test_tone().pcm)


@unittest.skipUnless(available(), "Install online voice dependencies")
class OnlineVoiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_voice_cache_works_offline_without_resending_text(self):
        with tempfile.TemporaryDirectory() as folder:
            synth = Synthesizer(folder, "edge:zh-CN-XiaoxiaoNeural")
            with patch("edge_tts.Communicate") as communicate:
                communicate.return_value.save = AsyncMock(side_effect=save_fixture)
                first = await synth.synthesize("嗯，我在听。")
                self.assertGreater(decode_audio(first).duration, 0)
                communicate.assert_called_once_with("嗯，我在听。", "zh-CN-XiaoxiaoNeural",
                    rate="-5%", connect_timeout=8, receive_timeout=15)
                communicate.side_effect = ConnectionError("offline")
                self.assertEqual(await synth.synthesize("嗯，我在听。"), first)
                self.assertEqual(communicate.call_count, 1)
                synth.voice = "edge:zh-CN-YunxiNeural"
                with self.assertRaises(RuntimeError):
                    await synth.synthesize("嗯，我在听。")
                self.assertEqual(synth.voice, "edge:zh-CN-YunxiNeural")
            await synth.close()

    async def test_failure_removes_partial_files_and_never_falls_back(self):
        with tempfile.TemporaryDirectory() as folder:
            synth = Synthesizer(folder, "edge:zh-CN-XiaoxiaoNeural")
            async def failed(path):
                Path(path).write_bytes(b"partial")
                raise ConnectionError("offline")
            with patch("edge_tts.Communicate") as communicate:
                communicate.return_value.save = AsyncMock(side_effect=failed)
                with self.assertRaises(RuntimeError):
                    await synth.synthesize("你好。")
            self.assertEqual(list(Path(folder).iterdir()), [])
            self.assertEqual(synth.voice, "edge:zh-CN-XiaoxiaoNeural")

    async def test_stop_cancels_online_generation_and_removes_partial(self):
        with tempfile.TemporaryDirectory() as folder:
            synth = Synthesizer(folder, "edge:zh-CN-XiaoxiaoNeural")
            started = asyncio.Event()
            async def waiting(path):
                Path(path).write_bytes(b"partial")
                started.set()
                await asyncio.Event().wait()
            with patch("edge_tts.Communicate") as communicate:
                communicate.return_value.save = AsyncMock(side_effect=waiting)
                task = asyncio.create_task(synth.synthesize("等待取消。"))
                await asyncio.wait_for(started.wait(), 2)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            self.assertEqual(list(Path(folder).iterdir()), [])

    async def test_presets_and_temporary_text_share_voice_and_pcm(self):
        with tempfile.TemporaryDirectory() as folder:
            c = Controller(ROOT, data_dir=folder)
            try:
                await c.configure({"mode":"loopback", "voice":"edge:zh-CN-XiaoxiaoNeural"})
                await c.connect_task
                c.start_session("ONLINE", "ABC")
                with patch("edge_tts.Communicate") as communicate:
                    communicate.return_value.save = AsyncMock(side_effect=save_fixture)
                    c.speak({"kind":"preset", "id":"ack"})
                    await c.pending
                    first = [e for e in c.events if e["event"] == "speech_ready"][-1]
                    c.stop()
                    c.set_stage("walk")
                    text = next(p["text"] for p in c.config["presets"] if p["id"] == "ack")
                    c.speak({"kind":"text", "text":text})
                    await c.pending
                    second = [e for e in c.events if e["event"] == "speech_ready"][-1]
                    self.assertEqual(first["pcm_sha256"], second["pcm_sha256"])
                    self.assertEqual(communicate.call_count, 1)
                details = voice_info(c.synth.voice)
                self.assertEqual(details["engine"], "microsoft-edge-online")
                self.assertEqual(details["speaker"], "zh-CN-XiaoxiaoNeural")
                with self.assertRaises(ValueError):
                    await c.select_voice("edge:zh-CN-YunxiNeural", 0)
            finally:
                await c.close()
