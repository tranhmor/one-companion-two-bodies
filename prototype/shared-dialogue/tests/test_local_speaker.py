"""Go2 voice on a chosen computer speaker; no robot link and no default-output fallback."""
import asyncio
import tempfile
import types
import unittest

from woz.local_speaker import LocalSpeakerAudio, output_names, select_speaker
from woz.body_router import BodyRouter
from woz.motion_runner import MotionRunner
from test_body_audio import audio_file


class FakeStream:
    def __init__(self, **kwargs): self.kwargs = kwargs; self.active = False; self.aborts = 0
    def start(self): self.active = True
    def abort(self): self.active = False; self.aborts += 1
    def close(self): self.active = False


class FakeSD:
    CallbackAbort = RuntimeError

    def __init__(self):
        self.devices = [{"name": "MacBook Air扬声器", "max_output_channels": 2, "hostapi": 0},
                        {"name": "Reachy Mini Audio", "max_output_channels": 2, "hostapi": 0},
                        {"name": "JBL Go 3", "max_output_channels": 2, "hostapi": 0},
                        {"name": "MacBook Air麦克风", "max_output_channels": 0, "hostapi": 0}]
    def query_devices(self): return self.devices
    def query_hostapis(self, index): return {"name": "Core Audio"}
    def RawOutputStream(self, **kwargs): self.stream = FakeStream(**kwargs); return self.stream


class SelectionTests(unittest.TestCase):
    def test_lists_outputs_without_reachy_or_inputs(self):
        self.assertEqual(output_names(FakeSD()), ["MacBook Air扬声器", "JBL Go 3"])

    def test_exact_and_partial_names(self):
        self.assertEqual(select_speaker(FakeSD(), "JBL Go 3")["index"], 2)
        self.assertEqual(select_speaker(FakeSD(), "jbl")["index"], 2)

    def test_never_picks_default_reachy_missing_or_ambiguous(self):
        sd = FakeSD()
        for wanted in ("", "  ", None):
            with self.assertRaises(ValueError): select_speaker(sd, wanted)
        with self.assertRaises(ValueError): select_speaker(sd, "Reachy")
        with self.assertRaises(ValueError): select_speaker(sd, "Sony")
        self.assertEqual(select_speaker(sd, "MacBook Air")["index"], 0)  # input-only device is skipped
        sd.devices.append({"name": "JBL Go 3 Pro", "max_output_channels": 2, "hostapi": 0})
        with self.assertRaises(ValueError): select_speaker(sd, "JBL")


class AdapterTests(unittest.IsolatedAsyncioTestCase):
    async def test_plays_on_chosen_speaker_and_stop_flushes(self):
        with tempfile.TemporaryDirectory() as folder:
            sd = FakeSD(); events = []
            adapter = LocalSpeakerAudio(lambda event, **fields: events.append(event), sd)
            await adapter.connect({"speaker": "JBL Go 3"})
            self.assertEqual(sd.stream.kwargs["device"], 2)
            self.assertEqual(sd.stream.kwargs["channels"], 2)
            self.assertIsNone(adapter.transport)
            await adapter.play(audio_file(folder), "one")
            block = bytearray(960 * 4)
            for _ in range(5): adapter._callback(block, 960, None, None)
            await asyncio.sleep(0)
            self.assertIn("device_audio_source_completed", events)
            self.assertEqual(block[:4], b"\1\0\1\0")  # mono voice duplicated to both channels
            await adapter.stop(); adapter._callback(block, 960, None, None)
            self.assertEqual(block, bytearray(960 * 4)); self.assertEqual(sd.stream.aborts, 1)
            with self.assertRaises(ValueError): await adapter.volume_control(5)
            await adapter.close()

    async def test_lost_speaker_blocks_audio(self):
        with tempfile.TemporaryDirectory() as folder:
            sd = FakeSD(); adapter = LocalSpeakerAudio(lambda *a, **k: None, sd)
            await adapter.connect({"speaker": "JBL"}); sd.stream.active = False
            with self.assertRaises(ValueError): await adapter.play(audio_file(folder), "stale")
            self.assertFalse(adapter.source.busy); await adapter.close()


class RouterTests(unittest.IsolatedAsyncioTestCase):
    async def test_speaker_route_is_opt_in_and_keeps_cable_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            router = BodyRouter(folder)
            self.assertEqual(router.configs["go2"]["audio_path"], "webrtc")
            self.assertEqual(router.validate("go2", {})["audio_path"], "webrtc")
            with self.assertRaises(ValueError): router.validate("go2", {"audio_path": "speaker"})
            with self.assertRaises(ValueError): router.validate("go2", {"audio_path": "bluetooth"})
            cfg = router.validate("go2", {"audio_path": "speaker", "speaker": " JBL Go 3 ",
                                          "network": "sta", "ip": ""})
            self.assertEqual(cfg, {"audio_path": "speaker", "speaker": "JBL Go 3", "network": "wired",
                                   "ip": "192.168.123.161", "key_file": "", "motion_link": False})
            with self.assertRaises(ValueError): router.validate("go2", {"network": "sta", "ip": ""})

    async def test_speaker_adapter_used_and_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            sd = FakeSD()
            router = BodyRouter(folder)
            router.speaker_factory = lambda emit: LocalSpeakerAudio(emit, sd)
            await router.connect("go2", {"audio_path": "speaker", "speaker": "JBL Go 3"})
            await router.tasks["go2"]
            self.assertTrue(router.go2_on_speaker())
            snap = router.snapshot()["go2"]
            self.assertTrue(snap["connected"]); self.assertEqual(snap["output_device"]["name"], "JBL Go 3")
            router.mode = "hardware"
            await router.play("go2", audio_file(folder), "req")
            self.assertTrue(router.adapters["go2"].source.busy)
            await router.close()
            reloaded = BodyRouter(folder)
            self.assertEqual(reloaded.configs["go2"]["speaker"], "JBL Go 3")


class MotionGuardTests(unittest.TestCase):
    def test_no_go2_motion_command_when_voice_is_on_speaker(self):
        with tempfile.TemporaryDirectory() as folder:
            bodies = types.SimpleNamespace(go2_on_speaker=lambda: True, adapters={})
            controller = types.SimpleNamespace(bodies=bodies, simulation=lambda: False, _allowed=lambda: None)
            runner = MotionRunner(controller, folder)
            runner.go2_armed, runner.go2_arm_preset = True, "stretch"
            with self.assertRaises(ValueError) as caught:
                runner.preflight_preset("go2", "stretch")
            self.assertIn("手柄", str(caught.exception))
            with self.assertRaises(ValueError): runner._go2_pubsub()
            bodies.go2_on_speaker = lambda: False
            runner.preflight_preset("go2", "stretch")  # cable route unchanged


if __name__ == "__main__":
    unittest.main()
