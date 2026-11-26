"""Realtime call against a local fake of the DashScope realtime protocol; no network, no robots."""
import asyncio
import base64
import json
import tempfile
import unittest
from array import array
from pathlib import Path
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase, TestServer

from woz.body_router import BodyRouter
from woz.motion_runner import MotionRunner
from woz.providers import ProviderSettings
from woz.realtime import LiveCall, RealtimeClient, RealtimeError, upsample
from woz.stream_source import StreamablePCM
from woz.workshop import WorkshopController
from woz.workshop_server import create_workshop_app
from test_workshop import FakeProvider, FakeSpeech


class FakeCloud:
    def __init__(self):
        self.events, self.ws, self.auth, self.model = [], None, None, None
        self.reject_status, self.reject_session = None, False
        self.connected = asyncio.Event()
        self.created_gate = self.updated_gate = None

    async def handler(self, request):
        self.auth, self.model = request.headers.get("Authorization"), request.query.get("model")
        if self.reject_status:
            return web.Response(status=self.reject_status)
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.ws = ws
        self.connected.set()
        if self.created_gate:
            await self.created_gate.wait()
        await ws.send_json({"type": "session.created"})
        async for message in ws:
            event = json.loads(message.data)
            self.events.append(event)
            if event["type"] == "session.update":
                if self.reject_session:
                    await ws.send_json({"type": "error", "error": {"code": "InvalidParameter", "message": "bad voice"}})
                else:
                    if self.updated_gate:
                        await self.updated_gate.wait()
                    await ws.send_json({"type": "session.updated", "session": event["session"]})
        return ws

    async def send(self, event):
        await self.ws.send_json(event)

    def of(self, kind):
        return [e for e in self.events if e["type"] == kind]


class FakeAdapter:
    def __init__(self, emit):
        self.emit, self.connected, self.volume = emit, False, None
        self.source = StreamablePCM(lambda *a, **k: None)

    async def connect(self, cfg):
        self.connected = True

    def ready(self):
        return self.connected

    async def play(self, path, request):
        pass

    async def stop(self):
        self.source.stop("operator")
        return {}

    async def volume_control(self, level=None):
        return 5

    async def close(self):
        self.connected = False


async def until(condition, timeout=3):
    end = asyncio.get_running_loop().time() + timeout
    while not condition():
        if asyncio.get_running_loop().time() > end:
            raise AssertionError("condition not reached")
        await asyncio.sleep(0.01)


def b64_pcm(seconds, value=1000):
    return base64.b64encode(array("h", [value] * int(24000 * seconds)).tobytes()).decode()


class LiveCallTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cloud = FakeCloud()
        app = web.Application()
        app.router.add_get("/api-ws/v1/realtime", self.cloud.handler)
        self.server = TestServer(app, host="127.0.0.1")
        await self.server.start_server()
        self.settings = ProviderSettings(Path(self.tmp.name) / "providers.json")
        self.settings.save({"qwen_key": "test-key", "realtime_voice": "Cherry",
                            "realtime_url": "ws://127.0.0.1:%d/api-ws/v1/realtime" % self.server.port})
        self.router = BodyRouter(self.tmp.name, {"reachy": FakeAdapter, "go2": FakeAdapter})
        self.c = WorkshopController(self.tmp.name, FakeProvider(), FakeSpeech(self.tmp.name), self.router)
        for body in ("reachy", "go2"):
            await self.router.connect(body, {})
            await self.router.tasks[body]
        await self.c.new_session("RT")
        await self.c.set_output("hardware")
        self.messages = []
        self.live = LiveCall(self.c, self.settings)

        async def notify(message):
            self.messages.append(message)
        self.live.notify = notify

    async def asyncTearDown(self):
        await self.live.end("test_done")
        await self.c.close()
        await self.server.close()
        self.tmp.cleanup()

    def source(self, body="reachy"):
        return self.router.adapters[body].source

    async def drain(self, body="reachy"):
        source = self.source(body)
        while source.streaming:
            source.render()
            await asyncio.sleep(0)

    async def start(self, **options):
        await self.live.start(options)
        await until(lambda: self.live.ready)

    async def reply(self, user="下午想去海边走走", agent="好呀，海边的风应该很舒服。", seconds=0.2):
        await self.cloud.send({"type": "input_audio_buffer.speech_started"})
        await self.cloud.send({"type": "input_audio_buffer.speech_stopped"})
        await self.cloud.send({"type": "conversation.item.input_audio_transcription.delta", "text": "下午", "stash": "想去"})
        await self.cloud.send({"type": "conversation.item.input_audio_transcription.completed", "transcript": user})
        await self.cloud.send({"type": "response.created", "response": {"id": "resp_1"}})
        await self.cloud.send({"type": "response.audio_transcript.delta", "delta": agent[:2]})
        await self.cloud.send({"type": "response.audio.delta", "delta": b64_pcm(seconds)})
        await until(lambda: self.live.phase == "speaking")
        await self.cloud.send({"type": "response.audio_transcript.done", "transcript": agent})
        await self.cloud.send({"type": "response.audio.done"})
        await self.cloud.send({"type": "response.done", "response": {"status": "completed"}})

    async def test_one_turn_goes_through_memory_body_and_log(self):
        self.c.memory.add("user", "我最近在剪片子。", "reachy", "keyboard")
        await self.start(silence_ms=500)
        update = self.cloud.of("session.update")[0]["session"]
        self.assertEqual(self.cloud.auth, "Bearer test-key")
        self.assertEqual(self.cloud.model, "qwen3.8-omni-flash-realtime")
        self.assertEqual(update["voice"], "Cherry")
        self.assertEqual(update["turn_detection"]["silence_duration_ms"], 500)
        self.assertIn("Reachy Mini 或 Go2", update["instructions"])
        self.assertIn("我最近在剪片子", update["instructions"])
        await self.live.feed_mic(bytes(16000 * 2 // 5))  # 200 ms
        await until(lambda: len(self.cloud.of("input_audio_buffer.append")) == 2)
        await self.reply()
        await until(lambda: any(t.role == "assistant" for t in self.c.memory.turns))
        self.assertTrue(self.source().streaming)
        await self.drain()
        await until(lambda: self.live.phase == "listening")
        user, agent = [t for t in self.c.memory.turns if t.source.startswith("realtime")]
        self.assertEqual((user.role, user.text, user.source), ("user", "下午想去海边走走", "realtime_asr"))
        self.assertEqual((agent.role, agent.source, agent.delivery), ("assistant", "realtime_omni", "source_completed"))
        events = [e["event"] for e in self.c.events]
        self.assertIn("realtime_first_audio", events)
        self.assertIn("realtime_reply", events)
        captions = [m for m in self.messages if m["type"] == "caption"]
        self.assertEqual(captions[0]["text"], "下午想去")
        self.assertTrue(any(m["type"] == "level" for m in self.messages))

    async def test_live_mini_nod_request_starts_during_audio_without_waiting_for_deepseek(self):
        requested = []

        async def request(method, route, body=None):
            if route == "daemon/status":
                return {"state": "running"}
            if method == "POST":
                requested.append(route.rsplit("/", 1)[-1])
                self.assertTrue(self.source().streaming)
                return {"uuid": "mock-nod"}
            return []

        self.live.motion = MotionRunner(self.c, self.tmp.name, request=request, enforce_control=True)
        self.live.action_agent.grants.add("reachy")
        self.settings.save({"realtime_model": "qwen3-omni-flash-realtime"})
        await self.start(motion_context_only=True)
        await self.reply(user="你能边回答边点点头吗？")
        self.assertEqual(requested, [])
        self.source().render()
        await until(lambda: requested)
        await self.live.motion.task
        self.assertEqual(requested, ["simple_nod"])
        self.assertTrue(any(e["event"] == "motion_accepted" for e in self.c.events))

    async def test_realtime_model_selects_mini_gestures_across_spoken_turns(self):
        requested = []

        async def robot_request(method, route, body=None):
            if route == "daemon/status":
                return {"state": "running"}
            if method == "POST":
                self.assertTrue(self.source().streaming)
                requested.append(route.rsplit("/", 1)[-1])
                return {"uuid": f"mock-move-{len(requested)}"}
            return []

        self.live.motion = MotionRunner(self.c, self.tmp.name, request=robot_request, enforce_control=True)
        self.live.action_agent.grants.add("reachy")
        await self.start(motion_context_only=True)
        tool = self.cloud.of("session.update")[0]["session"]["tools"][0]["function"]
        self.assertEqual(tool["name"], "schedule_mini_gesture")
        self.assertIn("cheerful1", tool["parameters"]["properties"]["gesture"]["enum"])
        self.assertNotIn("stretch", tool["parameters"]["properties"]["gesture"]["enum"])
        cases = [("我今天终于通过考试了！", "cheerful1"), ("好，我们就这么说定了。", "simple_nod")]
        for count, (text, preset) in enumerate(cases, 1):
            item, plan, voice = f"user{count}", f"plan{count}", f"voice{count}"
            await self.cloud.send({"type": "input_audio_buffer.speech_started", "item_id": item})
            await self.cloud.send({"type": "input_audio_buffer.speech_stopped", "item_id": item})
            await self.cloud.send({"type": "conversation.item.input_audio_transcription.completed",
                                   "item_id": item, "transcript": text})
            await self.cloud.send({"type": "response.created", "response": {"id": plan}})
            tool_call = {"type": "response.function_call_arguments.done", "response_id": plan,
                         "call_id": f"call{count}", "name": tool["name"],
                         "arguments": json.dumps({"gesture": preset})}
            await self.cloud.send(tool_call)
            await self.cloud.send(tool_call)  # Repeated delivery cannot queue a second device command.
            await self.cloud.send({"type": "response.done", "response": {"id": plan, "status": "completed"}})
            await until(lambda: len(self.cloud.of("response.create")) == count)
            self.assertEqual(len(self.cloud.of("conversation.item.create")), count)
            self.assertEqual(len(requested), count - 1)
            self.assertEqual(self.live.action_agent.preset, preset)

            await self.cloud.send({"type": "response.created", "response": {"id": voice}})
            await self.cloud.send({"type": "response.audio.delta", "response_id": voice, "delta": b64_pcm(0.5)})
            await until(lambda: self.source().streaming)
            self.source().render()
            await until(lambda: len(requested) == count)
            await self.live.motion.task
            await self.cloud.send({"type": "response.done", "response": {"id": voice, "status": "completed"}})
            await self.drain()
            await until(lambda: self.live.playback is None)

        await self.reply(user="现在请你歪一下头，同时用一句话跟我打招呼。", seconds=0.5)
        self.source().render()
        await until(lambda: len(requested) == 3)
        await self.live.motion.task
        self.assertEqual(requested, ["cheerful1", "simple_nod", "head_tilt_roll"])
        self.assertTrue(any(e.get("source") == "explicit_request" for e in self.c.events))

    async def test_active_call_refreshes_its_mini_tool_when_enabled_actions_change(self):
        self.live.motion = MotionRunner(self.c, self.tmp.name, enforce_control=True)
        self.live.action_agent.grants.add("reachy")
        await self.start(motion_context_only=True)
        self.live.action_agent.reset_turn("user1")
        self.assertIn("未", self.live.action_agent.schedule_mini_gesture("user1", '{"gesture":"attentive1"}'))
        await self.live.motion.set_mini_featured(False)
        await self.live.motion.set_mini_featured(True, preset="attentive1")
        await until(lambda: len(self.cloud.of("session.update")) == 2)
        tool = self.cloud.of("session.update")[-1]["session"]["tools"][0]["function"]
        self.assertEqual(tool["parameters"]["properties"]["gesture"]["enum"], ["attentive1"])
        self.live.action_agent.observe("user1", "请点头。")
        self.assertIsNone(self.live.action_agent.preset)
        self.live.action_agent.schedule_mini_gesture("user1", '{"gesture":"attentive1"}')
        self.assertEqual(self.live.action_agent.preset, "attentive1")

    async def test_response_with_voice_and_a_gesture_keeps_the_original_audio(self):
        self.live.motion = MotionRunner(self.c, self.tmp.name, enforce_control=True)
        self.live.action_agent.grants.add("reachy")
        await self.start(motion_context_only=True)
        await self.cloud.send({"type": "input_audio_buffer.speech_started", "item_id": "user1"})
        await self.cloud.send({"type": "input_audio_buffer.speech_stopped", "item_id": "user1"})
        await self.cloud.send({"type": "conversation.item.input_audio_transcription.completed",
                               "item_id": "user1", "transcript": "我们庆祝一下吧。"})
        await self.cloud.send({"type": "response.created", "response": {"id": "mixed"}})
        await self.cloud.send({"type": "response.audio.delta", "response_id": "mixed", "delta": b64_pcm(0.5)})
        await until(lambda: self.source().streaming)
        request = self.source().request_id
        queued = self.source().queued_seconds

        await self.cloud.send({"type": "response.created", "response": {"id": "duplicate1"}})
        await self.cloud.send({"type": "response.function_call_arguments.done", "response_id": "mixed",
                               "call_id": "call1", "name": "schedule_mini_gesture",
                               "arguments": '{"gesture":"cheerful1"}'})
        await self.cloud.send({"type": "response.done", "response": {"id": "mixed", "status": "completed",
                               "output": [{"content": [{"transcript": "真为你高兴。"}]}]}})
        await until(lambda: self.cloud.of("conversation.item.create"))
        self.assertFalse(self.cloud.of("response.create"))
        self.assertEqual(self.live.action_agent.preset, "cheerful1")

        await self.cloud.send({"type": "response.created", "response": {"id": "duplicate2"}})
        await self.cloud.send({"type": "response.audio.delta", "response_id": "duplicate2", "delta": b64_pcm(0.3)})
        await until(lambda: sum(e["event"] == "realtime_duplicate_reply_skipped" for e in self.c.events) == 2)
        self.assertEqual(self.source().request_id, request)
        self.assertEqual(self.source().queued_seconds, queued)
        self.assertEqual([turn.text for turn in self.c.memory.turns if turn.role == "assistant"], ["真为你高兴。"])
        # Check that only the duplicate is blocked, without activating a test motor.
        self.live.action_agent.revoke("reachy")
        await self.drain()
        await until(lambda: not self.live.speaking())
        await self.reply(user="那我们接着聊。", agent="好呀。")
        self.assertNotEqual(self.source().request_id, request)

    async def test_mini_idle_is_small_and_a_quiet_request_stops_further_motion(self):
        home = [0.2, -0.2]
        targets = []

        async def robot_request(method, route, body=None):
            if route == "daemon/status":
                return {"state": "running"}
            if route == "state/present_antenna_joint_positions":
                return home
            if route == "move/goto":
                targets.append(body["antennas"])
                self.assertEqual(set(body), {"antennas", "duration"})
                return {"uuid": f"idle-{len(targets)}"}
            return []

        async def immediate_sleep(seconds):
            return

        motion = MotionRunner(self.c, self.tmp.name, request=robot_request, enforce_control=True)
        motion.sleep = immediate_sleep
        self.live.motion = motion
        self.live.action_agent.grants.add("reachy")
        await self.start(motion_context_only=True)
        self.live.action_agent.next_idle = 0
        await self.live.action_agent.tick_idle()
        await motion.task
        self.assertEqual(len(targets), 2)
        self.assertLessEqual(max(abs(a - b) for a, b in zip(targets[0], home)), 0.05)
        self.assertEqual(targets[1], home)

        await self.reply(user="请保持不动，只用语音说你好。", seconds=0.5)
        self.assertTrue(self.live.action_agent.paused)
        self.live.action_agent.next_idle = 0
        await self.live.action_agent.tick_idle()
        self.assertIsNone(self.live.action_agent.preset)
        self.assertEqual(len(targets), 2)

    async def test_new_speech_stops_the_owned_idle_move_before_an_expression(self):
        idle_running = False
        commands = []

        async def robot_request(method, route, body=None):
            nonlocal idle_running
            if route == "daemon/status":
                return {"state": "running"}
            if route == "state/present_antenna_joint_positions":
                return [0.0, 0.0]
            if route == "move/running":
                return [{"uuid": "idle-owned"}] if idle_running else []
            if route == "move/goto":
                commands.append("idle")
                idle_running = True
                return {"uuid": "idle-owned"}
            if route == "move/stop":
                self.assertEqual(body, {"uuid": "idle-owned"})
                commands.append("stop_idle")
                idle_running = False
                return {}
            self.assertTrue(route.endswith("/simple_nod"))
            commands.append("nod")
            return {"uuid": "nod-owned"}

        motion = MotionRunner(self.c, self.tmp.name, request=robot_request, enforce_control=True)
        self.live.motion = motion
        self.live.action_agent.grants.add("reachy")
        await self.start(motion_context_only=True)
        self.live.action_agent.next_idle = 0
        await self.live.action_agent.tick_idle()
        await until(lambda: idle_running)
        await self.reply(user="请点头。", seconds=0.5)
        self.source().render()
        await until(lambda: "nod" in commands)
        await motion.task
        self.assertEqual(commands, ["idle", "stop_idle", "nod"])

    async def test_realtime_selected_gesture_is_discarded_if_permission_is_revoked_before_audio(self):
        async def unexpected_robot_request(*args):
            self.fail("The revoked gesture reached the Mini control service")

        self.live.motion = MotionRunner(self.c, self.tmp.name, request=unexpected_robot_request, enforce_control=True)
        self.live.action_agent.grants.add("reachy")
        await self.start(motion_context_only=True)
        await self.cloud.send({"type": "input_audio_buffer.speech_started", "item_id": "user1"})
        await self.cloud.send({"type": "input_audio_buffer.speech_stopped", "item_id": "user1"})
        await self.cloud.send({"type": "response.created", "response": {"id": "plan1"}})
        await self.cloud.send({"type": "response.function_call_arguments.done", "response_id": "plan1",
                               "call_id": "call1", "name": "schedule_mini_gesture",
                               "arguments": '{"gesture":"cheerful1"}'})
        await self.cloud.send({"type": "response.done", "response": {"id": "plan1", "status": "completed"}})
        await until(lambda: self.cloud.of("response.create"))
        self.assertEqual(self.live.action_agent.preset, "cheerful1")
        self.live.action_agent.revoke("reachy")

        await self.cloud.send({"type": "response.created", "response": {"id": "voice1"}})
        await self.cloud.send({"type": "response.audio.delta", "response_id": "voice1", "delta": b64_pcm(0.5)})
        await until(lambda: self.source().streaming)
        self.source().render()
        await self.live.action_agent.tick()
        self.assertIsNone(self.live.motion.task)
        self.assertIsNone(self.live.action_agent.preset)

    async def test_waits_for_both_session_events_before_listening(self):
        self.cloud.created_gate = asyncio.Event()
        self.cloud.updated_gate = asyncio.Event()
        startup = asyncio.create_task(self.live.start())
        try:
            await self.cloud.connected.wait()
            await asyncio.sleep(0.02)
            self.assertFalse(self.cloud.events)
            self.cloud.created_gate.set()
            await until(lambda: bool(self.cloud.of("session.update")))
            self.assertEqual(self.live.phase, "connecting")
            self.assertFalse(self.live.ready)
            await self.live.feed_mic(bytes(3200))
            self.assertFalse(self.cloud.of("input_audio_buffer.append"))
            self.cloud.updated_gate.set()
            await asyncio.wait_for(startup, 1)
            self.assertEqual(self.live.phase, "listening")
            self.assertTrue(self.live.ready)
        finally:
            self.cloud.created_gate.set()
            self.cloud.updated_gate.set()
            await asyncio.gather(startup, return_exceptions=True)

    async def test_session_ack_timeout_closes_call(self):
        self.cloud.updated_gate = asyncio.Event()
        try:
            with patch("woz.realtime.HANDSHAKE_TIMEOUT", 0.05):
                with self.assertRaisesRegex(ValueError, "超时"):
                    await self.live.start()
            self.assertFalse(self.live.active)
            self.assertIsNone(self.live.client)
            self.assertEqual(self.messages[-1]["type"], "ended")
        finally:
            self.cloud.updated_gate.set()

    async def test_busy_workbench_rejects_live_start(self):
        self.c.state = "generating"
        with self.assertRaises(ValueError):
            await self.live.start()
        self.assertFalse(self.cloud.connected.is_set())

    async def test_late_asr_does_not_block_cloud_reader_or_reverse_turns(self):
        await self.start()
        await self.cloud.send({"type": "input_audio_buffer.speech_started", "item_id": "user_1"})
        await self.cloud.send({"type": "input_audio_buffer.speech_stopped", "item_id": "user_1"})
        await self.cloud.send({"type": "response.created", "response": {"id": "resp_1"}})
        await self.cloud.send({"type": "response.done", "response": {"id": "resp_1", "status": "completed",
                              "output": [{"content": [{"text": "好呀。"}]}]}})
        await self.cloud.send({"type": "conversation.item.input_audio_transcription.completed",
                              "item_id": "user_1", "transcript": "去散步吧。"})
        await until(lambda: len(self.c.memory.turns) == 2, timeout=1)
        self.assertEqual([(turn.role, turn.text) for turn in self.c.memory.turns],
                         [("user", "去散步吧。"), ("assistant", "好呀。")])

    async def test_mic_is_gated_while_the_body_speaks_unless_barge_in(self):
        await self.start()
        await self.reply(seconds=0.5)
        sent = len(self.cloud.of("input_audio_buffer.append"))
        await self.live.feed_mic(bytes(3200 * 3))
        await asyncio.sleep(0.05)
        self.assertEqual(len(self.cloud.of("input_audio_buffer.append")), sent)
        await self.live.set_options({"barge": True})
        await self.live.feed_mic(bytes(3200 * 2))
        await until(lambda: len(self.cloud.of("input_audio_buffer.append")) == sent + 2)
        await self.drain()
        await until(lambda: not self.live.speaking())
        await self.cloud.send({"type": "input_audio_buffer.speech_started", "item_id": "user_2"})
        await self.cloud.send({"type": "input_audio_buffer.speech_stopped", "item_id": "user_2"})
        # A different reply is talking; the user starts speaking over it.
        await self.cloud.send({"type": "response.created", "response": {"id": "resp_2"}})
        await self.cloud.send({"type": "response.audio.delta", "delta": b64_pcm(0.5)})
        await until(lambda: self.source().streaming and self.live.phase == "speaking")
        await self.cloud.send({"type": "input_audio_buffer.speech_started"})
        await until(lambda: not self.source().streaming)
        await until(lambda: len(self.cloud.of("response.cancel")) == 1)
        self.assertTrue(any(m["type"] == "flush" for m in self.messages))
        self.assertIn("realtime_interrupted", [e["event"] for e in self.c.events])

    async def test_body_switch_moves_output_and_sends_handoff(self):
        await self.start()
        await self.reply()
        await self.drain()
        await self.live.suspend_for_switch()
        await self.c.switch("go2", False)
        await self.live.switch_body("go2")
        await until(lambda: self.live.body == "go2")
        await until(lambda: len(self.cloud.of("session.update")) == 2)
        self.assertIn("换身体后的接续", self.cloud.of("session.update")[1]["session"]["instructions"])
        self.assertIs(self.live.source, self.source("go2"))
        await self.reply(user="好啊，走慢一点", agent="好，我跟在你旁边。")
        await until(lambda: self.c.memory.turns[-1].body == "go2" and self.c.memory.turns[-1].role == "assistant")

    async def test_handoff_drops_queued_audio_and_excludes_unheard_context(self):
        await self.start()
        await self.reply(agent="这句话一帧也没播出", seconds=0.5)
        await until(lambda: len(self.c.memory.turns) == 2)
        self.assertTrue(self.source().streaming)
        await self.live.suspend_for_switch()
        self.assertFalse(self.source().streaming)
        await self.c.switch("go2", False)
        await self.live.switch_body("go2", continue_dialogue=True)
        await until(lambda: bool(self.cloud.of("response.create")))
        self.assertEqual(len(self.cloud.of("response.create")), 1)
        self.assertNotIn("这句话一帧也没播出", self.cloud.of("session.update")[-1]["session"]["instructions"])
        self.assertEqual(self.c.memory.turns[-1].delivery, "cancelled")

    async def test_handoff_marks_partial_audio_in_context(self):
        await self.start()
        await self.reply(agent="这句话只听了一部分", seconds=0.5)
        await until(lambda: len(self.c.memory.turns) == 2)
        self.source().render()
        await self.live.suspend_for_switch()
        await self.c.switch("go2", False)
        await self.live.switch_body("go2")
        history = self.cloud.of("session.update")[-1]["session"]["instructions"]
        self.assertIn("这句话只听了一部分", history)
        self.assertIn("可能只听到一部分", history)
        self.assertEqual(self.c.memory.turns[-1].delivery, "interrupted")

    async def test_takeover_or_pause_hangs_up(self):
        await self.start()
        await self.c.takeover()
        await until(lambda: self.messages and self.messages[-1]["type"] == "ended")
        self.assertFalse(self.live.active)
        self.assertIn("realtime_call_ended", [e["event"] for e in self.c.events])

    async def test_configuration_failures_are_explained(self):
        await self.live.end()
        empty = ProviderSettings(Path(self.tmp.name) / "empty.json")
        with self.assertRaisesRegex(ValueError, "百炼 API Key"):
            await LiveCall(self.c, empty).start()
        self.cloud.reject_session = True
        live = LiveCall(self.c, self.settings)
        with self.assertRaisesRegex(ValueError, "bad voice"):
            await live.start()
        self.assertFalse(live.active)
        self.assertIn("bad voice", live.error)
        self.cloud.reject_status = 401
        with self.assertRaisesRegex(ValueError, "百炼 Key 无效"):
            await LiveCall(self.c, self.settings).start()

    async def test_empty_voice_names_one_the_model_supports(self):
        settings = ProviderSettings(Path(self.tmp.name) / "novoice.json")
        settings.save({"qwen_key": "test-key",
                       "realtime_url": "ws://127.0.0.1:%d/api-ws/v1/realtime" % self.server.port})
        live = LiveCall(self.c, settings)
        await live.start()
        await until(lambda: live.ready)
        self.assertEqual(self.cloud.of("session.update")[-1]["session"]["voice"], "Tina")
        await live.end()

    async def test_cloud_error_then_close_is_shown_with_its_reason(self):
        await self.start()
        await self.cloud.send({"type": "error", "error": {"code": "COMMON_ERROR",
                               "message": "<400> InternalError.Algo.InvalidParameter: Voice 'Chelsie' is not supported."}})
        await self.cloud.ws.close()
        await until(lambda: self.messages and self.messages[-1]["type"] == "ended")
        self.assertIn("不支持所选音色", self.messages[-1]["message"])
        logged = [e for e in self.c.events if e["event"] == "realtime_error"][-1]
        self.assertIn("Chelsie", logged["message"])

    async def test_vad_sensitivity_options_update_live_and_fallback_for_legacy_models(self):
        await self.start(vad_type="semantic_vad", vad_threshold=0.8, noise_gate=30)
        first = self.cloud.of("session.update")[-1]["session"]["turn_detection"]
        self.assertEqual(first, {"type": "semantic_vad", "threshold": 0.8, "silence_duration_ms": 600})
        await self.live.set_options({"vad_type": "server_vad", "vad_threshold": 0.9, "noise_gate": 0})
        await until(lambda: len(self.cloud.of("session.update")) == 2)
        second = self.cloud.of("session.update")[-1]["session"]["turn_detection"]
        self.assertEqual(second, {"type": "server_vad", "threshold": 0.9, "silence_duration_ms": 600})
        with self.assertRaises(ValueError):
            await self.live.set_options({"vad_type": "unknown"})
        with self.assertRaises(ValueError):
            await self.live.set_options({"vad_threshold": 1.5})
        with self.assertRaises(ValueError):
            await self.live.set_options({"noise_gate": 120})
        await self.live.end()
        self.settings.save({"realtime_model": "qwen3-omni-flash-realtime"})
        await self.start(vad_type="semantic_vad", vad_threshold=0.75)
        legacy = self.cloud.of("session.update")[-1]["session"]["turn_detection"]
        self.assertEqual(legacy["type"], "server_vad")
        self.assertEqual(legacy["threshold"], 0.75)

    async def test_noise_gate_mutes_ambient_chunks_and_holds_tail_after_speech(self):
        await self.start(noise_gate=50)
        quiet = array("h", [200] * 1600).tobytes()   # RMS ~0.006 < 0.03 cutoff
        loud = array("h", [4000] * 1600).tobytes()   # RMS ~0.122 >= 0.03 cutoff
        await self.live.feed_mic(quiet)              # gated → all zeros
        await self.live.feed_mic(loud)               # opens gate → pass through
        await self.live.feed_mic(quiet)              # hold chunk 1 → pass through
        await self.live.feed_mic(quiet)              # hold chunk 2 → pass through
        await self.live.feed_mic(quiet)              # hold chunk 3 → pass through
        await self.live.feed_mic(quiet)              # hold expired → gated to zeros
        await until(lambda: len(self.cloud.of("input_audio_buffer.append")) == 6)
        sent = [base64.b64decode(e["audio"]) for e in self.cloud.of("input_audio_buffer.append")]
        self.assertEqual(sent[0], bytes(len(quiet)))
        self.assertEqual(sent[1], loud)
        self.assertEqual(sent[2], quiet)
        self.assertEqual(sent[3], quiet)
        self.assertEqual(sent[4], quiet)
        self.assertEqual(sent[5], bytes(len(quiet)))
        self.assertEqual(self.live.stats["gated_mic_ms"], 200)

    async def test_daemon_only_reachy_output_is_refused(self):
        self.router.adapters["reachy"].source = None
        with self.assertRaisesRegex(ValueError, "USB 声卡"):
            await self.live.start()
        self.assertFalse(self.live.active)


class StreamPieces(unittest.TestCase):
    def test_upsample_doubles_and_interpolates(self):
        out, last = upsample(array("h", [0, 100, 200]).tobytes(), 0)
        self.assertEqual(list(array("h", out)), [0, 0, 50, 100, 150, 200])
        self.assertEqual(last, 200)

    def test_stream_plays_until_end_and_reports(self):
        events = []
        source = StreamablePCM(lambda event, **f: events.append(event))
        source.begin_stream("r")
        source.feed(bytes(1920 * 2 + 10))
        self.assertTrue(source.busy)
        source.render(); source.render()
        self.assertTrue(source.streaming)       # underrun keeps the stream open
        source.end_stream()
        source.render()
        self.assertFalse(source.streaming)
        self.assertEqual(events, ["speech_source_started", "speech_source_completed"])
        source.begin_stream("y")
        with self.assertRaises(ValueError):
            source.begin_stream("z")  # one stream at a time
        source.stop("test")
        self.assertFalse(source.busy)


class LiveSocketTests(AioHTTPTestCase):
    async def get_application(self):
        self.tmp = tempfile.TemporaryDirectory()
        settings = ProviderSettings(Path(self.tmp.name) / "private.json")
        controller = WorkshopController(self.tmp.name, FakeProvider(), FakeSpeech(self.tmp.name))
        return create_workshop_app(Path(__file__).resolve().parents[1], "test-token", self.tmp.name, controller, settings)

    async def tearDownAsync(self):
        await super().tearDownAsync()
        self.tmp.cleanup()

    async def test_socket_needs_the_token_and_reports_missing_key(self):
        ws = await self.client.ws_connect("/live")
        await ws.send_json({"type": "hello", "token": "wrong"})
        message = await ws.receive()
        self.assertIn(message.type, {web.WSMsgType.CLOSE, web.WSMsgType.CLOSED, web.WSMsgType.CLOSING})
        ws = await self.client.ws_connect("/live")
        await ws.send_json({"type": "hello", "token": "test-token"})
        status = await ws.receive_json()
        self.assertEqual((status["type"], status["active"]), ("status", False))
        await ws.send_json({"type": "start"})
        error = await ws.receive_json()
        self.assertEqual(error["type"], "error")
        await ws.close()


if __name__ == "__main__":
    unittest.main()
