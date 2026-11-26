import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from woz.audio import decode_audio
from woz.controller import Controller
from woz.natural import available, VOICES, MODEL_SHA256, voice_info
from woz.network import AP_IP, WIRED_IP, connection_profile
from woz.speech import Synthesizer

ROOT = Path(__file__).resolve().parents[1]


class WirelessProfiles(unittest.TestCase):
    def test_ap_cannot_reuse_old_wired_address(self):
        self.assertEqual(connection_profile("ap", WIRED_IP), ("ap", AP_IP))
        self.assertEqual(connection_profile("wired", ""), ("wired", WIRED_IP))

    def test_sta_uses_explicit_wireless_address(self):
        self.assertEqual(connection_profile("sta", "192.168.8.123"), ("sta", "192.168.8.123"))
        for value in ("", "not-an-ip", "0.0.0.0", "224.0.0.1"):
            with self.assertRaises(ValueError):
                connection_profile("sta", value)
        with self.assertRaises(ValueError):
            connection_profile("remote", "192.168.8.123")


class VoiceRules(unittest.IsolatedAsyncioTestCase):
    async def test_missing_natural_model_never_calls_system_tts(self):
        with tempfile.TemporaryDirectory() as folder:
            synth = Synthesizer(Path(folder) / "cache", "kokoro:zf_001", natural_model_dir=Path(folder) / "missing")
            synth._command = AsyncMock()
            with self.assertRaises(ValueError):
                await synth.synthesize("不能偷偷更换声音。")
            synth._command.assert_not_awaited()
            with self.assertRaises(ValueError):
                voice_info("kokoro:unknown")

    async def test_controller_forces_ap_endpoint_and_records_voice_identity(self):
        with tempfile.TemporaryDirectory() as folder:
            c = Controller(ROOT, data_dir=folder)
            try:
                with patch("woz.controller.Transport.connect", new=AsyncMock()):
                    await c.configure({"mode":"go2", "network":"ap", "ip":WIRED_IP,
                                       "voice":"Microsoft Huihui Desktop"})
                    await c.connect_task
                self.assertEqual(c.settings["ip"], AP_IP)
                self.assertEqual(c.state()["network"], "ap")
            finally:
                await c.close()


@unittest.skipUnless(available(), "Install the local natural voice model to run real inference")
class NaturalInference(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.s = Synthesizer(Path(self.tmp.name), "kokoro:zf_001")

    async def asyncTearDown(self):
        await self.s.close()
        self.tmp.cleanup()

    async def test_real_pcm_cache_voice_separation_and_worker_reuse(self):
        one = await self.s.synthesize("你好，我在这里陪着你。")
        pid = self.s.worker.pid
        pcm = decode_audio(one)
        self.assertGreater(pcm.duration, 0.5)
        stamp = one.stat().st_mtime_ns
        self.assertEqual(await self.s.synthesize("你好，我在这里陪着你。"), one)
        self.assertEqual(one.stat().st_mtime_ns, stamp)
        other_text = await self.s.synthesize("这是临时输入的新回复。")
        self.assertEqual(self.s.worker.pid, pid)
        self.assertNotEqual(decode_audio(other_text).sha256, pcm.sha256)
        self.s.voice = "kokoro:zm_009"
        other_voice = await self.s.synthesize("你好，我在这里陪着你。")
        self.assertNotEqual(other_voice, one)
        self.assertNotEqual(decode_audio(other_voice).sha256, pcm.sha256)

    async def test_cancel_terminates_real_worker_and_drops_pending_file(self):
        task = asyncio.create_task(self.s.synthesize("这是一段用于验证停止合成的长文字。" * 20))
        await asyncio.sleep(0.2)
        worker = self.s.worker
        self.assertIsNotNone(worker)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertIsNotNone(worker.returncode)
        self.assertIsNone(self.s.worker)
        self.assertEqual(list(Path(self.tmp.name).glob("pending-*")), [])
        self.assertEqual(list(Path(self.tmp.name).glob("*.wav")), [])

    async def test_fixed_and_temporary_replies_keep_same_model_across_stages(self):
        with tempfile.TemporaryDirectory() as folder:
            c = Controller(ROOT, data_dir=folder)
            try:
                await c.configure({"mode":"loopback", "voice":"kokoro:zf_001"})
                await c.connect_task
                c.start_session("NEURAL", "ABC")
                preset = next(p for p in c.config["presets"] if p["id"] == "ack")
                c.speak({"kind":"preset", "id":"ack"})
                await c.pending
                first = [e for e in c.events if e["event"] == "speech_ready"][-1]
                c.stop()
                c.set_stage("walk")
                c.speak({"kind":"text", "text":preset["text"]})
                await c.pending
                second = [e for e in c.events if e["event"] == "speech_ready"][-1]
                self.assertEqual(first["pcm_sha256"], second["pcm_sha256"])
                requests = [e for e in c.events if e["event"] == "speech_requested"]
                self.assertEqual({e["voice"] for e in requests}, {"kokoro:zf_001"})
                self.assertTrue(all(e["voice_details"]["model_archive_sha256"] == MODEL_SHA256 for e in requests))
                manifest = json.loads(c.logfile.with_name("manifest.json").read_text())
                self.assertEqual(manifest["voice_details"]["sid"], VOICES["kokoro:zf_001"]["sid"])
                before = c.synth.voice
                with self.assertRaises(ValueError):
                    await c.select_voice("kokoro:zm_009", 0)
                self.assertEqual(c.synth.voice, before)
            finally:
                await c.close()
