import asyncio
from array import array
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
import wave

from aiohttp.test_utils import AioHTTPTestCase
from woz.audio import decode_audio, test_tone
from woz.controller import Controller
from woz.server import create_app, CONTROLLER
from woz.speech import Synthesizer
from woz.natural import available

ROOT = Path(__file__).resolve().parents[1]


async def until(predicate, seconds=5):
    async def wait():
        while not predicate():
            await asyncio.sleep(0.025)
    await asyncio.wait_for(wait(), seconds)


class AudioIntegration(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "config").mkdir()
        shutil.copy(ROOT / "config/experiment.json", root / "config/experiment.json")
        self.c = Controller(root)

    async def asyncTearDown(self):
        await self.c.close()
        self.tmp.cleanup()

    async def test_real_webrtc_signal_stop_and_repeated_utterances(self):
        # This is a real-time latency check. asyncio stack-trace collection
        # on this Windows host reduces the codec loop from ~50 to ~8 frames/s.
        # Keep the 1 s bound and run with the application's normal loop mode.
        # Other async tests retain unittest's default debug instrumentation.
        loop = asyncio.get_running_loop()
        previous_debug = loop.get_debug()
        loop.set_debug(False)
        try:
            await self.c.configure({"mode":"loopback"})
            await self.c.connect_task
            self.assertTrue(self.c.transport.connected)
            self.c.start_session("LOOPBACK", "ABC")
            self.c.set_stage("walk")
            transport = self.c.transport
            self.c.speak({"kind":"tone"})
            await until(lambda: transport.stats["nonzero_frames"] >= 5)
            self.c.stop()
            # Encoded packets already in the receiver jitter buffer cannot be recalled.
            # Bound the decoded tail rather than assuming remote sample-level silence.
            await until(lambda: transport.stats["peak"] < 30, seconds=1.0)
            await asyncio.sleep(0.15)
            before = transport.stats["nonzero_frames"]
            await asyncio.sleep(0.15)
            self.assertEqual(transport.stats["nonzero_frames"], before)
            self.assertLess(transport.stats["peak"], 30)
            self.c.speak({"kind":"tone"})
            await until(lambda: transport.stats["nonzero_frames"] > before + 5)
            self.assertIs(self.c.transport, transport)  # same persistent connection
        finally:
            loop.set_debug(previous_debug)

    async def test_actual_chinese_tts_decodes_and_crosses_webrtc(self):
        if sys.platform != "win32" and not shutil.which("espeak-ng"):
            self.skipTest("No installed offline synthesizer")
        # Controller's temporary root deliberately has no scripts; synthesizer
        # locates the fixed script next to its own source, never from user text.
        voices = await self.c.synth.voices()
        chinese = next((v for v in voices if v["language"].startswith("zh")), None)
        if chinese is None:
            self.skipTest("No installed Chinese voice")
        await self.c.configure({"mode":"loopback", "voice":chinese["name"]})
        await self.c.connect_task
        self.assertTrue(self.c.transport.connected)
        self.c.start_session("CHINESE", "ABC")
        text = "你好，我会在这里陪着你。"
        self.c.speak({"kind":"text", "text":text})
        await self.c.pending
        self.assertTrue(self.c.sources["local"].busy)
        await until(lambda: self.c.transport.stats["nonzero_frames"] >= 5)
        ready = [e for e in self.c.events if e["event"] == "speech_ready"]
        first_hash = ready[-1]["pcm_sha256"]
        self.c.stop()
        self.c.set_stage("walk")
        self.c.speak({"kind":"text", "text":text})
        await self.c.pending
        second = [e for e in self.c.events if e["event"] == "speech_ready"][-1]
        self.assertEqual(first_hash, second["pcm_sha256"])
        self.assertEqual(self.c.sources["dog"].clip.sha256, first_hash)


class ServerIntegration(AioHTTPTestCase):
    async def get_application(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "config").mkdir()
        shutil.copy(ROOT / "config/experiment.json", root / "config/experiment.json")
        return create_app(root, token="test-token")

    async def tearDownAsync(self):
        await super().tearDownAsync()
        self.tmp.cleanup()

    def headers(self, **extra):
        return {"X-WOZ-Token":"test-token", **extra}

    async def post(self, **payload):
        return await self.client.post("/api/action", json=payload, headers=self.headers())

    async def test_auth_and_cross_origin_requests_are_rejected(self):
        response = await self.client.get("/api/state")
        self.assertEqual(response.status, 403)
        response = await self.client.get("/api/state", headers=self.headers(Origin="https://elsewhere.example"))
        self.assertEqual(response.status, 403)
        response = await self.client.get("/api/state", headers=self.headers())
        self.assertEqual(response.status, 200)

    async def test_upload_audio_play_export_and_unknown_actions(self):
        c = self.app[CONTROLLER]
        await self.post(action="connect", mode="loopback")
        await c.connect_task
        response = await self.post(action="start", participant="HTTP", order="BAC")
        self.assertEqual(response.status, 200)
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as wav:
            wav.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
            wav.writeframes(test_tone().pcm)
        response = await self.client.post("/api/upload", data=buffer.getvalue(), headers=self.headers())
        self.assertEqual(response.status, 200)
        clip = await response.json()
        response = await self.post(action="speak", kind="file", id=clip["id"])
        self.assertEqual(response.status, 200)
        await until(lambda: c.transport.stats["nonzero_frames"] >= 5)
        await self.post(action="stop")
        await self.post(action="marker", kind="movement_started", note="=NOT_A_FORMULA")
        response = await self.client.get("/api/export", headers=self.headers())
        self.assertEqual(response.status, 200)
        exported = await response.text()
        self.assertIn("speech_source_started", exported)
        self.assertIn("'=NOT_A_FORMULA", exported)
        response = await self.post(action="speak", kind="file", id="../outside")
        self.assertEqual(response.status, 400)
        response = await self.post(action="unknown")
        self.assertEqual(response.status, 400)

    async def test_invalid_upload_is_removed(self):
        response = await self.client.post("/api/upload", data=b"not an audio file", headers=self.headers())
        self.assertEqual(response.status, 400)
        folder = self.app[CONTROLLER].runtime / "uploads"
        self.assertEqual(list(folder.iterdir()), [])

    async def test_voice_preview_requires_token_and_valid_selection(self):
        response = await self.client.post("/api/voice-preview", json={"voice":"kokoro:zf_001"})
        self.assertEqual(response.status, 403)
        response = await self.client.post("/api/voice-preview", json={"voice":"kokoro:zf_001", "rate":99}, headers=self.headers())
        self.assertEqual(response.status, 400)

    @unittest.skipUnless(available(), "Install natural voice model to test actual preview")
    async def test_natural_preview_returns_real_audio_without_robot_or_session(self):
        response = await self.client.post("/api/voice-preview", json={"voice":"kokoro:zf_001", "rate":0}, headers=self.headers())
        self.assertEqual(response.status, 200)
        self.assertEqual(response.content_type, "audio/wav")
        with wave.open(io.BytesIO(await response.read()), "rb") as wav:
            self.assertGreater(wav.getnframes(), wav.getframerate())
        c = self.app[CONTROLLER]
        self.assertIsNone(c.session)
        self.assertIsNone(c.transport)
        self.assertIn("media-src 'self' blob:", response.headers["Content-Security-Policy"])

    async def test_preview_cannot_play_during_experiment(self):
        c = self.app[CONTROLLER]
        await self.post(action="connect", mode="loopback")
        await c.connect_task
        await self.post(action="start", participant="NO_PREVIEW", order="ABC")
        response = await self.client.post("/api/voice-preview", json={"voice":"kokoro:zf_001"}, headers=self.headers())
        self.assertEqual(response.status, 400)


if __name__ == "__main__":
    unittest.main()
