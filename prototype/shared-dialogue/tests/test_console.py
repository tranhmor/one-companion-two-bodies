"""One console for both bodies: say / move / switch through the same API an agent would use.

Real controller, memory, body router, motion runner and HTTP server; fake body adapters,
a fake Reachy control service and a fake Go2 data channel. No hardware, no paid calls.
"""
import asyncio
import base64
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from test_realtime import FakeCloud, until
from test_workshop import FakeProvider, FakeSpeech
from woz.body_router import BodyRouter
from woz.go2_link import Go2SpeakerWithLink
from woz.providers import ProviderError, ProviderSettings, Providers
from woz.stream_source import StreamablePCM
from woz.workshop import WorkshopController
from woz.workshop_server import create_workshop_app

TOKEN = "test-token"


class FakePubSub:
    """The slice of the Go2 WebRTC data channel MotionRunner uses."""

    def __init__(self):
        self.subscriptions, self.requests = {}, []

    def subscribe(self, topic, callback):
        self.subscriptions[topic] = callback
        if topic == "rt/lf/sportmodestate":  # a dog standing still
            asyncio.get_running_loop().call_soon(callback, {"data": {
                "body_height": 0.32, "velocity": [0.0, 0.0, 0.0], "yaw_speed": 0.0,
                "imu_state": {"rpy": [0.0, 0.0, 0.0]}}})

    def unsubscribe(self, topic):
        self.subscriptions.pop(topic, None)

    async def publish_request_new(self, topic, payload):
        self.requests.append((topic, payload))
        return {"data": {"header": {"status": {"code": 0}}}}


def fake_transport():
    return SimpleNamespace(connected=True, conn=SimpleNamespace(
        datachannel=SimpleNamespace(pub_sub=FakePubSub())))


class FakeBody:
    """A body output that 'plays' at once: accepted → started, like a real adapter's events."""
    with_link = False

    def __init__(self, emit):
        self.emit, self.connected, self.volume = emit, False, None
        self.source = StreamablePCM(lambda *a, **k: None)
        self.transport = fake_transport() if self.with_link else None
        self.played = []

    async def connect(self, cfg):
        self.connected = True

    def ready(self):
        return self.connected

    async def play(self, path, request):
        self.played.append(request)
        self.emit("device_audio_accepted", request_id=request)
        self.emit("device_audio_started", request_id=request)

    async def stop(self):
        self.source.stop("operator")
        return {}

    async def volume_control(self, level=None):
        return 5

    async def close(self):
        self.connected = False


class FakeGo2(FakeBody):
    with_link = True


class FakeLink(FakeGo2):
    """Stands in for Go2Audio when it only carries motion."""


class FakeDaemon:
    """Reachy control service routes used by MotionRunner, with no robot behind them."""

    def __init__(self):
        self.calls, self.status = [], {"state": "running"}

    async def __call__(self, method, route, body=None):
        self.calls.append((method, route))
        if route == "daemon/status":
            return self.status
        if route == "move/running":
            return []
        if route.startswith("move/play/"):
            return {"uuid": "move-1"}
        if route == "move/stop":
            return {}
        raise AssertionError(route)

    def plays(self):
        return [route for method, route in self.calls if route.startswith("move/play/")]


class ConsoleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.runtime = Path(temp.name)
        self.router = BodyRouter(self.runtime, {"reachy": FakeBody, "go2": FakeGo2})
        self.provider = FakeProvider()
        self.controller = WorkshopController(self.runtime, self.provider, FakeSpeech(self.runtime), self.router)
        self.settings = ProviderSettings(self.runtime / "providers.private.json")
        app = create_workshop_app(Path(__file__).resolve().parents[1], TOKEN, self.runtime,
                                  self.controller, self.settings, agent_motion=True)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.motion = self.controller.live.motion
        self.daemon = FakeDaemon()
        self.motion.request = self.daemon
        self.motion.control = "woz"  # most tests drive gestures by hand; the lock has its own tests

    async def hardware(self):
        for body in ("reachy", "go2"):
            await self.router.connect(body, {})
            await self.router.tasks[body]
        await self.controller.set_output("hardware")

    async def post(self, path, data):
        return await self.client.post("/api/workshop/" + path, json=data, headers={"X-WOZ-Token": TOKEN})

    async def caps(self):
        response = await self.client.get("/api/workshop/console", headers={"X-WOZ-Token": TOKEN})
        self.assertEqual(response.status, 200)
        return await response.json()

    def gesture(self, caps, body, preset):
        return next(g for g in caps["bodies"][body]["gestures"] if g["id"] == preset)

    async def wait_motion_done(self):
        await until(lambda: self.motion.task is None or self.motion.task.done())

    # ---------- reading the console ----------
    async def prepare_agent_call(self, body):
        self.settings.save({"deepseek_key": "test"})
        await self.hardware()
        await self.post("command", {"action": "new", "group": "AGENT"})
        await self.post("command", {"action": "switch", "body": body})
        await self.post("motion", {"action": "control", "mode": "agent"})
        live = self.controller.live
        live.body, live.phase = body, "listening"
        live.active = live.ready = live.motion_context_only = True
        live.source = self.router.adapters[body].source
        response = await self.post("motion", {"action": "call_permission", "body": body, "enabled": True})
        self.assertEqual(response.status, 200, await response.text())
        self.assertTrue((await self.caps())["bodies"][body]["call_permission"])
        return live

    async def speak_turn(self, send, item):
        await send({"type": "input_audio_buffer.speech_started", "item_id": item})
        await send({"type": "input_audio_buffer.speech_stopped", "item_id": item})
        await send({"type": "conversation.item.input_audio_transcription.completed",
                    "item_id": item, "transcript": "我终于做完啦"})
        await send({"type": "response.created", "response": {"id": item}})
        await send({"type": "response.audio.delta", "response_id": item,
                    "delta": base64.b64encode(bytes(9600)).decode()})

    async def test_turn_decides_once_at_playback_and_revoke_blocks_next_turn(self):
        live = await self.prepare_agent_call("reachy")
        planner = self.provider.choose_call_action = AsyncMock(return_value="simple_nod")
        await self.speak_turn(live._on_event, "first")
        await live.action_agent.plan
        await live.action_agent.tick()
        self.assertFalse(self.daemon.plays())
        live.source.render()
        await live.action_agent.tick()
        await live.motion_task
        await live.action_agent.tick()
        self.assertEqual(len(self.daemon.plays()), 1)
        await self.post("motion", {"action": "call_permission", "body": "reachy", "enabled": False})
        await self.speak_turn(live._on_event, "second")
        live.source.render()
        await live.action_agent.tick()
        self.assertEqual(planner.await_count, 1)
        self.assertEqual(len(self.daemon.plays()), 1)

    async def test_go2_call_permission_is_scoped_and_waits_for_physical_evidence(self):
        live = await self.prepare_agent_call("go2")
        self.provider.choose_call_action = AsyncMock(return_value="stretch")
        await self.speak_turn(live._on_event, "first")
        await live.action_agent.plan
        live.source.render()
        await live.action_agent.tick()
        bus = self.router.adapters["go2"].transport.conn.datachannel.pub_sub
        await until(lambda: self.motion.go2_ack)
        cb = bus.subscriptions["rt/lf/sportmodestate"]
        def sample(height):
            cb({"data": {"body_height": height, "velocity": [0., 0., 0.], "yaw_speed": 0.}})
        sample(0.24)
        deadline = asyncio.get_running_loop().time() + 3.5
        while not live.motion_task.done() and asyncio.get_running_loop().time() < deadline:
            sample(0.32)
            await asyncio.sleep(.04)
        await asyncio.wait_for(asyncio.shield(live.motion_task), 1.5)
        self.assertEqual(self.motion.status, "completed", self.motion.error)
        self.assertFalse(self.motion.go2_waiting)
        self.assertEqual(len(bus.requests), 1)
        self.assertIn("go2", live.action_agent.grants)
        await live.end()
        self.assertFalse(live.action_agent.grants)

    async def test_agent_realtime_websocket_from_handshake_to_gesture(self):
        cloud = FakeCloud()
        cloud_app = web.Application()
        cloud_app.router.add_get("/realtime", cloud.handler)
        async with TestServer(cloud_app) as server:
            self.settings.save({
                "qwen_key": "fake-key", "deepseek_key": "fake-key",
                "realtime_model": "qwen3-omni-flash-realtime-2025-09-15",
                "realtime_url": f"ws://127.0.0.1:{server.port}/realtime",
            })
            await self.hardware()
            await self.post("command", {"action": "new", "group": "LIVE-AGENT"})
            await self.post("motion", {"action": "control", "mode": "agent"})
            grant = await self.post("motion", {"action": "call_permission", "body": "reachy", "enabled": True})
            self.assertEqual(grant.status, 200, await grant.text())
            async with self.client.ws_connect("/live") as ws:
                await ws.send_json({"type": "hello", "token": TOKEN})
                self.assertEqual((await ws.receive_json(timeout=3))["type"], "status")
                await ws.send_json({"type": "start"})
                live = self.controller.live
                await until(lambda: live.ready)
                self.assertTrue(cloud.of("session.update"))
                provider = Providers(self.settings)
                provider._post = AsyncMock(return_value=(
                    '{"actions":[{"type":"gesture","value":"simple_nod"}]}', "fake-plan"))
                self.controller.providers = provider
                await self.speak_turn(cloud.send, "live-turn")
                await until(lambda: bool(live.action_agent.preset) and live.source.streaming)
                self.assertFalse(self.daemon.plays())
                live.source.render()
                await until(lambda: bool(self.daemon.plays()))
                self.assertEqual(len(self.daemon.plays()), 1)
                self.assertEqual(provider._post.await_count, 1)
                await ws.send_json({"type": "stop"})
                await until(lambda: not live.active and not live.action_agent.grants)

    async def test_cortex_output_accepts_only_one_registered_gesture(self):
        provider = Providers(SimpleNamespace(load=lambda: {
            "deepseek_key": "test", "deepseek_url": "https://example.invalid",
            "deepseek_model": "test",
        }))
        messages = [{"role": "user", "content": "我把作业交了"}]
        actions = [{"id": "simple_nod"}]
        for payload, expected in [
            ('{"actions":[]}', None),
            ('{"actions":[{"type":"gesture","value":"simple_nod"}]}', "simple_nod"),
            ('{"actions":[{"name":"gesture","value":"simple_nod"}]}', "simple_nod"),
        ]:
            provider._post = AsyncMock(return_value=(payload, "test"))
            self.assertEqual(await provider.choose_call_action(messages, "reachy", actions), expected)
        for payload in [
            '{"actions":[{"type":"gesture","value":"stretch"}]}',
            '{"actions":[{"type":"gesture","value":12}]}',
            '{"actions":[{"type":"speak","value":"hello"}]}',
            '{"actions":[{"type":"gesture","value":"simple_nod"},{"type":"gesture","value":"simple_nod"}]}',
        ]:
            provider._post = AsyncMock(return_value=(payload, "test"))
            with self.assertRaises(ProviderError):
                await provider.choose_call_action(messages, "reachy", actions)

    async def test_console_needs_the_token(self):
        self.assertEqual((await self.client.get("/api/workshop/console")).status, 403)
        self.assertEqual((await self.client.post("/api/workshop/console", json={"say": "你好"})).status, 403)

    async def test_preview_lists_both_bodies_and_every_gesture_with_a_reason(self):
        await self.post("command", {"action": "new", "group": "C"})
        caps = await self.caps()
        self.assertEqual(caps["output_mode"], "preview")
        self.assertEqual(caps["current_body"], "reachy")
        mini = caps["bodies"]["reachy"]
        self.assertEqual(len(mini["gestures"]), 104)
        self.assertEqual(sum(g["featured"] for g in mini["gestures"]), 7)
        self.assertEqual({g["category"] for g in mini["gestures"]}, set(mini["categories"]))
        go2 = caps["bodies"]["go2"]
        self.assertEqual(len(go2["gestures"]), 26)
        self.assertEqual(sum(g["featured"] for g in go2["gestures"]), 7)
        self.assertEqual({g["category"] for g in go2["gestures"]}, set(go2["categories"]))
        self.assertEqual(self.gesture(caps, "reachy", "simple_nod")["status"], "ready")
        self.assertEqual(self.gesture(caps, "go2", "stretch")["status"], "blocked")
        self.assertIn("切换", self.gesture(caps, "go2", "stretch")["reason"])
        self.assertEqual(self.gesture(caps, "go2", "squat")["status"], "blocked")
        self.assertEqual(caps["bodies"]["reachy"]["voice"]["route"], "computer")

    async def test_mini_action_choices_support_single_selection_bulk_selection_and_persistence(self):
        selection = {"action": "mini_featured", "preset": "attentive1", "enabled": True}
        self.assertEqual((await self.post("motion", selection)).status, 200)
        self.assertTrue(self.gesture(await self.caps(), "reachy", "attentive1")["featured"])
        reloaded = type(self.motion)(self.controller, self.motion.mini_featured_file.parent)
        self.assertIn("attentive1", reloaded.mini_featured)

        await self.post("motion", {"action": "mini_featured_all", "enabled": True})
        self.assertTrue(all(g["featured"] for g in (await self.caps())["bodies"]["reachy"]["gestures"]))
        await self.post("motion", {"action": "mini_featured_all", "enabled": False})
        self.assertFalse(any(g["featured"] for g in (await self.caps())["bodies"]["reachy"]["gestures"]))
        reloaded = type(self.motion)(self.controller, self.motion.mini_featured_file.parent)
        self.assertEqual(reloaded.mini_featured, [])
        self.assertEqual((await self.post("motion", {**selection, "preset": "unknown"})).status, 400)

    async def test_set_featured_and_go2_move_lock_work_for_both_bodies(self):
        # Batch set_featured for both Mini and Go2 with disk persistence
        res = await self.post("motion", {"action": "set_featured", "body": "go2",
                                         "presets": ["handshake", "dip_hold", "step_forward"]})
        self.assertEqual(res.status, 200, await res.text())
        caps = await self.caps()
        go2_featured = [g["id"] for g in caps["bodies"]["go2"]["gestures"] if g["featured"]]
        self.assertEqual(set(go2_featured), {"handshake", "dip_hold", "step_forward"})
        reloaded = type(self.motion)(self.controller, self.motion.go2_featured_file.parent)
        self.assertEqual(reloaded.go2_featured, ["handshake", "dip_hold", "step_forward"])

        res = await self.post("motion", {"action": "set_featured", "body": "reachy",
                                         "presets": ["simple_nod", "dance1"]})
        self.assertEqual(res.status, 200, await res.text())
        self.assertEqual(set(self.motion.mini_featured), {"simple_nod", "dance1"})
        self.assertEqual((await self.post("motion", {"action": "set_featured", "body": "go2",
                                                     "presets": ["nope"]})).status, 400)

        # In preview, micro-step is ready once switched to Go2
        await self.post("command", {"action": "new", "group": "M"})
        await self.post("command", {"action": "switch", "body": "go2"})
        self.assertEqual(self.gesture(await self.caps(), "go2", "step_forward")["status"], "ready")

        # On hardware, micro-step is blocked until go2_move_allowed is enabled
        await self.hardware()
        caps = await self.caps()
        self.assertFalse(caps["motion"]["go2_move_allowed"])
        step = self.gesture(caps, "go2", "step_forward")
        self.assertEqual(step["status"], "blocked")
        self.assertIn("微步", step["reason"])
        self.assertEqual((await self.post("console", {"motion": "step_forward", "body": "go2",
                                                      "allow_go2_once": True})).status, 400)
        res = await self.post("motion", {"action": "go2_move_allowed", "enabled": True})
        self.assertEqual(res.status, 200, await res.text())
        caps = await self.caps()
        self.assertTrue(caps["motion"]["go2_move_allowed"])
        self.assertEqual(self.gesture(caps, "go2", "step_forward")["status"], "needs_permission")

    async def test_hardware_view_shows_routes_links_and_permissions(self):
        await self.hardware()
        await self.post("command", {"action": "new", "group": "C"})
        caps = await self.caps()
        reachy, go2 = caps["bodies"]["reachy"], caps["bodies"]["go2"]
        self.assertTrue(reachy["motion_link"]["ready"])  # the fake control service answers
        self.assertEqual(self.gesture(caps, "reachy", "simple_nod")["status"], "needs_permission")
        self.assertEqual(go2["voice"]["route"], "webrtc")
        self.assertTrue(go2["motion_link"]["ready"])
        self.daemon.status = {"state": "running", "simulation_enabled": True}
        self.controller.live.motion.request = self.daemon
        from woz import console as console_module
        console_module.PROBE_SECONDS = 0
        try:
            caps = await self.caps()
        finally:
            console_module.PROBE_SECONDS = 3.0
        self.assertFalse(caps["bodies"]["reachy"]["motion_link"]["ready"])
        self.assertIn("模拟", caps["bodies"]["reachy"]["motion_link"]["label"])

    # ---------- say ----------
    async def test_say_keeps_model_mode_and_marks_the_source(self):
        await self.post("command", {"action": "new", "group": "C"})
        response = await self.post("console", {"say": "我在这儿。"})
        self.assertEqual(response.status, 200, await response.text())
        await self.controller.pending
        turn = self.controller.memory.turns[-1]
        self.assertEqual((turn.role, turn.source, turn.body), ("assistant", "woz", "reachy"))
        self.assertEqual(self.controller.mode, "model_auto")
        response = await self.post("console", {"say": "我是 Agent 说的。", "actor": "agent"})
        self.assertEqual(response.status, 200)
        await self.controller.pending
        self.assertEqual(self.controller.memory.turns[-1].source, "agent")
        self.assertEqual(self.provider.contexts, [], "a fixed line must not call the model")

    async def test_say_to_the_other_body_switches_first_and_plays_there(self):
        await self.hardware()
        await self.post("command", {"action": "new", "group": "C"})
        response = await self.post("console", {"say": "我们出去走走。", "body": "go2"})
        self.assertEqual(response.status, 200, await response.text())
        result = await response.json()
        self.assertTrue(result["switched"])
        await self.controller.pending
        self.assertEqual(self.controller.body, "go2")
        self.assertEqual(self.router.adapters["go2"].played, [result["request_id"]])
        self.assertEqual(self.router.adapters["reachy"].played, [])

    # ---------- move ----------
    async def test_mini_gesture_needs_the_operator_permission(self):
        await self.hardware()
        await self.post("command", {"action": "new", "group": "C"})
        response = await self.post("console", {"motion": "simple_nod"})
        self.assertEqual(response.status, 400)
        self.assertEqual(self.daemon.plays(), [])
        await self.post("motion", {"action": "arm", "enabled": True})
        response = await self.post("console", {"motion": "simple_nod"})
        self.assertEqual(response.status, 200, await response.text())
        await self.wait_motion_done()
        self.assertEqual(self.daemon.plays(),
                         ["move/play/recorded-move-dataset/pollen-robotics/reachy-mini-dances-library/simple_nod"])

    async def test_say_and_move_starts_the_gesture_with_the_voice(self):
        await self.hardware()
        await self.post("command", {"action": "new", "group": "C"})
        await self.post("motion", {"action": "arm", "enabled": True})
        response = await self.post("console", {"say": "好呀。", "motion": "cheerful1"})
        self.assertEqual(response.status, 200, await response.text())
        await self.controller.pending
        await until(lambda: self.daemon.plays())
        await self.wait_motion_done()
        self.assertEqual(self.daemon.plays(),
                         ["move/play/recorded-move-dataset/pollen-robotics/reachy-mini-emotions-library/cheerful1"])
        self.assertEqual(self.controller.memory.turns[-1].text, "好呀。")

    async def test_simulated_reachy_service_never_counts_as_a_real_move(self):
        await self.hardware()
        await self.post("command", {"action": "new", "group": "C"})
        await self.post("motion", {"action": "arm", "enabled": True})
        self.daemon.status = {"state": "running", "mockup_sim_enabled": True}
        response = await self.post("console", {"motion": "simple_nod"})
        self.assertEqual(response.status, 200)  # accepted to run; the runner then refuses the service
        await self.wait_motion_done()
        self.assertEqual(self.daemon.plays(), [])
        self.assertEqual(self.motion.status, "fault")
        self.assertIn("模拟", self.motion.error)
        self.assertIsNone((await self.caps())["last_action"])

    async def test_bad_requests_change_nothing(self):
        await self.hardware()
        await self.post("command", {"action": "new", "group": "C"})
        before = (self.controller.body, len(self.controller.memory.turns))
        for data in ({"say": "x", "unknown": 1}, {"motion": "moonwalk"}, {"say": "  "}, {},
                     {"say": "你好", "actor": "robot"}, {"say": "到狗那边", "body": "go2", "motion": "simple_nod"}):
            response = await self.post("console", data)
            self.assertEqual(response.status, 400, data)
        self.assertEqual((self.controller.body, len(self.controller.memory.turns)), before)
        self.assertEqual(self.daemon.plays(), [])

    # ---------- Go2 ----------
    async def test_new_voice_commands_follow_sequence_stop_when_go2_is_in_flight(self):
        await self.hardware()
        await self.post("command", {"action": "new", "group": "C"})
        await self.post("command", {"action": "switch", "body": "go2"})
        for path, payload in (("command", {"action": "manual", "text": "新的语音"}),
                              ("console", {"say": "新的语音"})):
            with self.subTest(path=path):
                await self.post("motion", {"action": "go2_arm", "enabled": True, "preset": "stretch"})
                result = await self.post("motion", {"action": "run", "steps": [
                    {"type": "go2_move", "preset": "stretch"}, {"type": "switch", "body": "reachy"}]})
                self.assertEqual(result.status, 200, await result.text())
                await until(lambda: self.motion.go2_waiting)
                readiness = await self.post("motion", {"action": "go2_readiness"})
                self.assertEqual(readiness.status, 400, await readiness.text())
                result = await self.post(path, payload)
                self.assertEqual(result.status, 400, await result.text())
                self.assertIn("后续步骤已取消", (await result.json())["error"])
                self.assertEqual(self.controller.body, "go2")
                self.assertFalse(self.controller.memory.turns)
                result = await self.post("motion", {"action": "go2_clear_unobserved", "not_observed": True})
                self.assertEqual(result.status, 200, await result.text())

    async def test_go2_gesture_needs_its_own_permission_each_time_and_a_confirmation(self):
        await self.hardware()
        await self.post("command", {"action": "new", "group": "C"})
        await self.post("console", {"say": "换我来。", "body": "go2"})
        await self.controller.pending
        caps = await self.caps()
        self.assertEqual(self.gesture(caps, "go2", "stretch")["status"], "needs_permission")
        self.assertEqual((await self.post("console", {"motion": "stretch"})).status, 400)
        pubsub = self.router.adapters["go2"].transport.conn.datachannel.pub_sub
        self.assertEqual(pubsub.requests, [])
        confirmed = {"motion": "stretch", "body": "go2", "allow_go2_once": True}
        await self.post("motion", {"action": "control", "mode": "agent"})
        self.assertEqual((await self.post("console", confirmed)).status, 400)
        self.assertIsNone((await self.caps())["bodies"]["go2"]["permission"]["armed_preset"])
        await self.post("motion", {"action": "control", "mode": "woz"})
        response = await self.post("console", confirmed)
        self.assertEqual(response.status, 200, await response.text())
        await self.wait_motion_done()
        self.assertEqual(pubsub.requests, [("rt/api/sport/request", {"api_id": 1017, "parameter": "{}"})])
        caps = await self.caps()
        self.assertTrue(caps["bodies"]["go2"]["permission"]["awaiting_observation"])
        self.assertEqual(self.gesture(caps, "go2", "stretch")["status"], "blocked")
        await self.post("motion", {"action": "go2_confirm", "observed": True})
        caps = await self.caps()
        self.assertEqual(self.gesture(caps, "go2", "stretch")["status"], "needs_permission")  # used up
        self.assertEqual(len(pubsub.requests), 1)

    async def test_go2_sway_is_available_on_panel_with_one_woz_permission(self):
        await self.hardware()
        await self.post("command", {"action": "new", "group": "C"})
        await self.post("command", {"action": "switch", "body": "go2"})
        await self.post("motion", {"action": "control", "mode": "woz"})
        self.motion.sleep = AsyncMock()
        sway = self.gesture(await self.caps(), "go2", "sway")
        self.assertEqual(sway["label"], "左右摆身")
        self.assertEqual(sway["status"], "needs_permission")
        pubsub = self.router.adapters["go2"].transport.conn.datachannel.pub_sub
        self.assertEqual((await self.post("console", {"motion": "sway"})).status, 400)
        self.assertEqual(pubsub.requests, [])
        response = await self.post("console", {"motion": "sway", "body": "go2", "allow_go2_once": True})
        self.assertEqual(response.status, 200, await response.text())
        await self.wait_motion_done()
        self.assertEqual(self.motion.go2_ack, {"code": 0})
        self.assertEqual(pubsub.requests[0][1]["api_id"], 1002)
        self.assertEqual(json.loads(pubsub.requests[-1][1]["parameter"]), {"x": 0, "y": 0, "z": 0})
        self.assertTrue((await self.caps())["bodies"]["go2"]["permission"]["awaiting_observation"])

    async def test_agent_can_use_official_go2_action_after_matching_permission(self):
        await self.hardware()
        await self.post("command", {"action": "new", "group": "C"})
        await self.post("command", {"action": "switch", "body": "go2"})
        await self.post("motion", {"action": "control", "mode": "agent"})
        pubsub = self.router.adapters["go2"].transport.conn.datachannel.pub_sub
        response = await self.post("console", {"motion": "heart", "actor": "agent"})
        self.assertEqual(response.status, 400)
        self.assertEqual(pubsub.requests, [])
        caps = await self.caps()
        self.assertEqual(self.gesture(caps, "go2", "heart")["status"], "needs_permission")
        twist = self.gesture(caps, "go2", "twist")
        self.assertEqual(twist["status"], "needs_permission")
        await self.post("motion", {"action": "go2_arm", "enabled": True, "preset": "heart"})
        response = await self.post("console", {"motion": "heart", "actor": "agent"})
        self.assertEqual(response.status, 200, await response.text())
        await self.wait_motion_done()
        self.assertEqual(pubsub.requests, [("rt/api/sport/request", {"api_id": 1036, "parameter": "{}"})])

    # ---------- who controls gestures: Agent or WoZ (manual) ----------
    async def test_motion_control_switch_never_touches_the_dialogue_mode(self):
        await self.post("command", {"action": "new", "group": "C"})
        response = await self.post("motion", {"action": "control", "mode": "agent"})
        self.assertEqual(response.status, 200, await response.text())
        self.assertEqual((await response.json())["control"], "agent")
        self.assertEqual(self.controller.mode, "model_auto")
        caps = await self.caps()
        self.assertEqual(caps["motion"]["control"], "agent")
        self.assertEqual(self.controller.events[-1]["event"], "motion_control")
        self.assertEqual((await self.post("motion", {"action": "control", "mode": "manual"})).status, 400)

    async def test_operator_gestures_are_locked_until_woz_is_on(self):
        await self.post("command", {"action": "new", "group": "C"})
        await self.post("motion", {"action": "control", "mode": "agent"})
        response = await self.post("console", {"motion": "simple_nod"})
        self.assertEqual(response.status, 400)
        self.assertIn("WoZ", (await response.json())["error"])
        self.assertEqual((await self.post("console", {"motion": "simple_nod", "actor": "agent"})).status, 200)
        await self.wait_motion_done()
        self.assertEqual((await self.post("console", {"say": "说话不受影响。"})).status, 200)

    async def test_mac_agent_mode_rejects_legacy_gestures_but_allows_voice_only_sequences(self):
        await self.post("command", {"action": "new", "group": "C"})
        await self.post("motion", {"action": "control", "mode": "agent"})
        self.assertEqual((await self.post("motion", {"action": "play", "preset": "simple_nod"})).status, 400)
        self.assertEqual((await self.post("motion", {"action": "run", "steps": [
            {"type": "move", "preset": "simple_nod"}]})).status, 400)
        self.assertEqual((await self.post("motion", {"action": "run", "steps": [
            {"type": "say", "text": "语音继续"}]})).status, 200)

    async def test_agent_gestures_are_refused_while_woz_is_on(self):
        await self.post("command", {"action": "new", "group": "C"})
        response = await self.post("console", {"motion": "simple_nod", "actor": "agent"})
        self.assertEqual(response.status, 400)
        self.assertIn("WoZ", (await response.json())["error"])

    async def test_capabilities_report_the_last_started_gesture(self):
        await self.post("command", {"action": "new", "group": "C"})
        self.assertIsNone((await self.caps())["last_action"])
        await self.post("motion", {"action": "control", "mode": "agent"})
        await self.post("console", {"motion": "simple_nod", "actor": "agent"})
        await self.wait_motion_done()
        last = (await self.caps())["last_action"]
        self.assertEqual((last["preset"], last["body"], last["actor"]), ("simple_nod", "reachy", "agent"))


class Go2SpeakerLinkTests(unittest.IsolatedAsyncioTestCase):
    """Voice on a Bluetooth speaker, gestures over a WebRTC link: both from one console."""

    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.runtime = Path(temp.name)
        self.router = BodyRouter(self.runtime, {"reachy": FakeBody, "go2": FakeGo2})
        self.router.speaker_factory = FakeBody  # speaker only: no transport
        self.router.linked_speaker_factory = lambda emit: Go2SpeakerWithLink(
            emit, speaker_factory=FakeBody, link_factory=FakeLink)
        self.controller = WorkshopController(self.runtime, FakeProvider(), FakeSpeech(self.runtime), self.router)
        app = create_workshop_app(Path(__file__).resolve().parents[1], TOKEN, self.runtime, self.controller,
                                  ProviderSettings(self.runtime / "providers.private.json"))
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.controller.live.motion.control = "woz"

    async def post(self, path, data):
        return await self.client.post("/api/workshop/" + path, json=data, headers={"X-WOZ-Token": TOKEN})

    async def connect_go2(self, **settings):
        response = await self.post("command", {"action": "connect", "body": "go2", "settings": {
            "audio_path": "speaker", "speaker": "JBL Go 3", "network": "sta", "ip": "192.168.1.20", **settings}})
        self.assertEqual(response.status, 200, await response.text())
        await self.router.tasks["go2"]

    def test_link_needs_a_real_address_and_old_configs_still_load(self):
        with self.assertRaises(ValueError):
            self.router.validate("go2", {"audio_path": "speaker", "speaker": "JBL", "motion_link": True,
                                         "network": "sta", "ip": ""})
        cfg = self.router.validate("go2", {"audio_path": "speaker", "speaker": "JBL", "network": "sta", "ip": ""})
        self.assertFalse(cfg["motion_link"])
        with self.assertRaises(ValueError):
            self.router.validate("go2", {"audio_path": "webrtc", "motion_link": "yes"})

    def test_lan_hint_names_the_missing_subnet_but_never_blocks(self):
        from woz.go2_link import lan_hint
        self.assertIsNone(lan_hint("wired", "127.0.0.1"))
        self.assertIn("192.168.123.50", lan_hint("wired", "198.51.100.7"))  # TEST-NET-2: on no local card
        self.assertIsNone(lan_hint("sta", "not-an-ip"))

    async def test_failed_go2_connect_explains_a_missing_subnet(self):
        class Broken(FakeGo2):
            async def connect(self, cfg):
                raise RuntimeError("ICE failed")
        router = BodyRouter(self.runtime, {"reachy": FakeBody, "go2": Broken})
        await router.connect("go2", {"audio_path": "webrtc", "network": "sta", "ip": "198.51.100.7"})
        await router.tasks["go2"]
        self.assertEqual(router.states["go2"]["state"], "fault")
        self.assertIn("同网段", router.states["go2"]["error"])

    async def test_speaker_without_link_refuses_gestures(self):
        await self.connect_go2()
        await self.controller.set_output("hardware")
        await self.controller.new_session("S")
        await self.controller.switch("go2")
        self.assertFalse(self.router.go2_motion_link())
        response = await self.post("motion", {"action": "go2_arm", "enabled": True, "preset": "stretch"})
        self.assertEqual(response.status, 400)
        self.assertIn("动作链路", (await response.json())["error"])

    async def test_speaker_with_link_plays_voice_on_speaker_and_gestures_on_the_link(self):
        await self.connect_go2(motion_link=True)
        self.assertTrue(self.router.go2_motion_link())
        self.assertTrue(self.router.snapshot()["go2"]["motion_link"])
        adapter = self.router.adapters["go2"]
        await self.controller.set_output("hardware")
        await self.post("command", {"action": "new", "group": "S"})
        await self.post("command", {"action": "switch", "body": "go2"})
        response = await self.post("motion", {"action": "go2_arm", "enabled": True, "preset": "stretch"})
        self.assertEqual(response.status, 200, await response.text())
        response = await self.post("console", {"say": "伸个懒腰。", "motion": "stretch"})
        self.assertEqual(response.status, 200, await response.text())
        await self.controller.pending
        motion = self.controller.live.motion
        await until(lambda: motion.go2_waiting)
        self.assertEqual(len(adapter.speaker.played), 1)  # the voice went to the speaker
        self.assertEqual(adapter.link.transport.conn.datachannel.pub_sub.requests,
                         [("rt/api/sport/request", {"api_id": 1017, "parameter": "{}"})])
        self.assertIs(adapter.source, adapter.speaker.source)  # realtime replies stream to the speaker

    async def test_losing_the_link_is_a_lost_body(self):
        await self.connect_go2(motion_link=True)
        await self.controller.set_output("hardware")
        await self.controller.new_session("S")
        await self.controller.switch("go2")
        adapter = self.router.adapters["go2"]
        adapter.link.connected = False
        adapter._link_event("device_connection_lost", reason="transport_disconnected")
        self.assertEqual(self.router.states["go2"]["state"], "fault")
        self.assertIsNone(self.controller.body)
        self.assertEqual(self.controller.state, "fault")
