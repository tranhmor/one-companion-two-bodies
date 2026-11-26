import asyncio
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import AsyncMock

from woz.audio import PCMSource, SILENCE, test_tone
from woz.controller import Controller

ROOT = Path(__file__).resolve().parents[1]


class FakeTransport:
    connected = True
    stats = {}
    def ready_for(self, target):
        return self.connected
    async def close(self):
        self.connected = False


class SourceTests(unittest.TestCase):
    def test_stop_discards_remaining_audio(self):
        events = []
        source = PCMSource(lambda e, **f: events.append((e, f)))
        source.play(test_tone(), "reply")
        self.assertNotEqual(source.render(), SILENCE)
        source.stop()
        for _ in range(4):
            self.assertEqual(source.render(), SILENCE)
        self.assertTrue(any(e == "speech_stopped" for e, _ in events))

    def test_double_click_does_not_queue(self):
        source = PCMSource(lambda *a, **kw: None)
        source.play(test_tone(), "one")
        with self.assertRaises(ValueError):
            source.play(test_tone(), "two")
        self.assertEqual(source.request_id, "one")

    def test_microphone_backlog_is_bounded_and_cleared(self):
        source = PCMSource(lambda *a, **kw: None)
        source.live = True
        for _ in range(12):
            source.push_live(b"\1\0" * 960)
        self.assertEqual(len(source.live_queue), 5)
        self.assertEqual(source.dropped, 7)
        source.stop()
        self.assertEqual(source.live_queue, [])
        self.assertEqual(source.render(), SILENCE)


class ControllerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "config").mkdir()
        shutil.copy(ROOT / "config/experiment.json", root / "config/experiment.json")
        self.c = Controller(root)
        self.c.transport = FakeTransport()
        self.c.start_session("TEST", "ABC")

    async def asyncTearDown(self):
        await self.c.close()
        self.tmp.cleanup()

    async def test_same_condition_memory_survives_handoff_only(self):
        key = self.c.memory_add("喜欢安静", True)
        self.c.set_stage("walk")
        self.assertEqual(self.c.target(), "dog")
        self.assertEqual(self.c.state()["memory"][0]["id"], key)
        self.c.finish_condition()
        self.assertEqual(self.c.condition, "B")
        self.assertEqual(self.c.state()["memory"], [])
        with self.assertRaises(ValueError):
            self.c.memory_delete(key)
        self.c.set_stage("walk")
        self.assertEqual(self.c.routine(), "changed")
        self.c.finish_condition()
        self.c.set_stage("walk")
        self.assertEqual(self.c.condition, "C")
        self.assertEqual(self.c.target(), "local")

    async def test_unapproved_memory_is_rejected_and_deleted_text_not_logged(self):
        with self.assertRaises(ValueError):
            self.c.memory_add("private text", False)
        key = self.c.memory_add("private text", True)
        self.c.memory_delete(key)
        self.assertNotIn("private text", self.c.logfile.read_text(encoding="utf-8"))

    async def test_stop_during_tts_cannot_later_speak(self):
        started = asyncio.Event()
        async def slow(text):
            started.set()
            await asyncio.sleep(20)
        self.c.synth.synthesize = slow
        self.c.speak({"text": "这句话不应播放"})
        await started.wait()
        task = self.c.pending
        self.c.stop()
        await asyncio.gather(task, return_exceptions=True)
        self.assertFalse(self.c.preparing)
        self.assertFalse(any(s.busy for s in self.c.sources.values()))
        self.assertEqual(self.c.sources["local"].render(), SILENCE)

    async def test_stage_change_cancels_inflight_preparation(self):
        self.c.synth.synthesize = AsyncMock(side_effect=lambda text: asyncio.sleep(20))
        self.c.speak({"kind": "tone"})
        task = self.c.pending
        self.c.set_stage("walk")
        await asyncio.gather(task, return_exceptions=True)
        self.assertFalse(any(s.busy for s in self.c.sources.values()))

    async def test_pause_and_resume_never_restart_previous_reply(self):
        self.c.speak({"kind": "tone"})
        await self.c.pending
        self.assertTrue(self.c.sources["local"].busy)
        self.c.set_paused(True)
        self.assertEqual(self.c.sources["local"].render(), SILENCE)
        with self.assertRaises(ValueError):
            self.c.speak({"kind": "tone"})
        self.c.set_paused(False)
        self.assertFalse(self.c.sources["local"].busy)

    async def test_questionnaire_forces_silence(self):
        self.c.speak({"kind": "tone"})
        await self.c.pending
        self.c.set_stage("questionnaire")
        self.assertFalse(self.c.sources["local"].busy)
        with self.assertRaises(ValueError):
            self.c.speak({"kind": "tone"})

    async def test_voice_settings_locked_during_session(self):
        with self.assertRaises(ValueError):
            await self.c.configure({"mode": "loopback", "voice": "different"})

    async def test_disconnect_flushes_audio_and_blocks_new_speech(self):
        self.c.speak({"kind": "tone"})
        await self.c.pending
        await self.c.disconnect()
        self.assertFalse(any(s.busy for s in self.c.sources.values()))
        with self.assertRaises(ValueError):
            self.c.speak({"kind": "tone"})

    async def test_failure_pauses_until_operator_resumes(self):
        self.c._failed("test_failure")
        self.assertTrue(self.c.paused)
        with self.assertRaises(ValueError):
            self.c.speak({"kind": "tone"})

    async def test_logs_keep_all_events_beyond_ui_window(self):
        path = self.c.logfile
        for i in range(350):
            self.c.emit("test_event", index=i)
        logs = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len([x for x in logs if x["event"] == "test_event"]), 350)
        self.assertLessEqual(len(self.c.events), 300)
        self.assertEqual([x["seq"] for x in logs], sorted({x["seq"] for x in logs}))

    async def test_session_end_erases_memory_and_new_participant_is_clean(self):
        self.c.memory_add("private text", True)
        await self.c.end_session()
        self.assertEqual(self.c.memory, {"A": {}, "B": {}, "C": {}})
        self.c.start_session("NEXT", "CAB")
        self.assertEqual(self.c.condition, "C")
        self.assertEqual(self.c.state()["memory"], [])

    async def test_microphone_watchdog_stops_stale_lease(self):
        import time
        class Stream:
            stopped = False
            def abort(self): self.stopped = True
            def close(self): pass
        stream = Stream()
        self.c.mic = stream
        self.c.mic_heartbeat = self.c.mic_started = time.monotonic() - 2
        watchdog = asyncio.create_task(self.c.watchdog())
        await asyncio.sleep(0.16)
        watchdog.cancel()
        await asyncio.gather(watchdog, return_exceptions=True)
        self.assertTrue(stream.stopped)
        self.assertIsNone(self.c.mic)

    async def test_audibility_confirmation_does_not_carry_across_outputs(self):
        self.c.marker({"kind":"heard"})
        self.assertTrue(self.c.audible)
        self.c.set_stage("walk")
        self.assertFalse(self.c.audible)
        self.c.marker({"kind":"heard"})
        self.c.finish_condition()
        self.assertFalse(self.c.audible)

    async def test_private_data_directory_can_be_separate_from_shared_sources(self):
        private = Path(self.tmp.name) / "personal-state"
        other = Controller(self.c.root, data_dir=private)
        other.transport = FakeTransport()
        other.start_session("PRIVATE", "ABC")
        self.assertTrue(other.logfile.is_relative_to(private.resolve()))
        await other.close()

    async def test_log_write_failure_mutes_and_blocks_further_speech(self):
        class BrokenLog:
            def open(self, *args, **kwargs):
                raise OSError("disk unavailable")
        self.c.speak({"kind":"tone"})
        await self.c.pending
        self.c.logfile = BrokenLog()
        self.c.emit("test_disk_failure")
        await asyncio.sleep(0)
        self.assertTrue(self.c.paused)
        self.assertEqual(self.c.log_error, "OSError")
        self.assertEqual(self.c.sources["local"].render(), SILENCE)
        with self.assertRaises(ValueError):
            self.c.speak({"kind":"tone"})


if __name__ == "__main__":
    unittest.main()
