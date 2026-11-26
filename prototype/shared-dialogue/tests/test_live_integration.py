"""Check workbench commands against a local realtime server and fake body outputs."""
import asyncio
import tempfile
import unittest
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from test_realtime import FakeAdapter, FakeCloud, until
from test_workshop import FakeProvider, FakeSpeech
from woz.body_router import BodyRouter
from woz.providers import ProviderSettings
from woz.workshop import WorkshopController
from woz.workshop_server import create_workshop_app


class LiveIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        runtime = Path(temp.name)
        self.cloud = FakeCloud()
        self.upgrade_received = asyncio.Event()
        self.release_upgrade = asyncio.Event()
        cloud_app = web.Application()
        cloud_app.router.add_get("/realtime", self.cloud.handler)
        cloud_app.router.add_get("/stalled", self.stalled_upgrade)
        self.cloud_server = TestServer(cloud_app)
        await self.cloud_server.start_server()
        self.addAsyncCleanup(self.cloud_server.close)
        self.settings = ProviderSettings(runtime / "providers.private.json")
        self.settings.save({"qwen_key": "fake-key", "realtime_url": self.cloud_url("realtime")})
        router = BodyRouter(runtime, {"reachy": FakeAdapter, "go2": FakeAdapter})
        self.controller = WorkshopController(runtime, FakeProvider(), FakeSpeech(runtime), router)
        for body in ("reachy", "go2"):
            await router.connect(body, {})
            await router.tasks[body]
        await self.controller.new_session("TEST")
        await self.controller.set_output("hardware")
        app = create_workshop_app(Path(__file__).resolve().parents[1], "test-token", runtime,
                                  self.controller, self.settings)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.ws = await self.client.ws_connect("/live")
        await self.ws.send_json({"type": "hello", "token": "test-token"})
        self.assertEqual((await self.ws.receive_json())["type"], "status")

    def cloud_url(self, path):
        return f"ws://127.0.0.1:{self.cloud_server.port}/{path}"

    async def stalled_upgrade(self, request):
        self.upgrade_received.set()
        await self.release_upgrade.wait()
        return web.Response(status=404)

    async def command(self, action, **fields):
        return await self.client.post("/api/workshop/command", json={"action": action, **fields},
                                      headers={"X-WOZ-Token": "test-token"})

    async def test_live_continue_replies_through_the_new_body_without_legacy_generation(self):
        await self.ws.send_json({"type": "start"})
        live = self.controller.live
        await until(lambda: live.ready)
        self.controller.memory.add("user", "我们聊聊片头", "reachy", "realtime_asr")
        response = await self.command("switch", body="go2", **{"continue": True})
        self.assertEqual(response.status, 200)
        self.assertFalse(self.controller.providers.contexts, "DeepSeek ran during a realtime handoff")
        await until(lambda: live.body == "go2" and live.ready and self.cloud.of("response.create"))
        self.assertIs(live.source, self.controller.bodies.adapters["go2"].source)

    async def test_rehearsed_tone_reaches_a_running_call_without_scripting_lines(self):
        await self.ws.send_json({"type": "start"})
        live = self.controller.live
        await until(lambda: live.ready)
        self.assertNotIn("schedule_mini_gesture", str(self.cloud.of("session.update")[-1]["session"].get("tools")))
        before = len(self.cloud.of("session.update"))
        response = await self.client.post("/api/workshop/studio", headers={"X-WOZ-Token": "test-token"}, json={
            "action": "rehearsal", "active": True,
            "design": {"name": "等一等", "intent": "用户想事情时安静等待",
                       "bodies": {
                           "reachy": {"clips": [], "sounds": [], "notes": "桌面右前方，不触碰用户", "tone": "轻声、放慢"},
                           "go2": {"clips": [], "sounds": [], "notes": "侧前方一臂距离停步", "tone": "简短平稳"},
                       }}})
        self.assertEqual(response.status, 200, await response.text())
        await until(lambda: len(self.cloud.of("session.update")) > before)
        instructions = self.cloud.of("session.update")[-1]["session"]["instructions"]
        self.assertIn("用户想事情时安静等待", instructions)
        self.assertIn("桌面右前方，不触碰用户", instructions)
        self.assertIn("轻声、放慢", instructions)
        self.assertNotIn("侧前方一臂距离停步", instructions)
        self.assertNotIn("简短平稳", instructions)
        self.assertIn("台词仍根据当前对话生成", instructions)
        self.assertIn("不要直接复述或点破", instructions)
        self.assertIn("不要口头播报动作", instructions)
        updated = [e for e in self.controller.events if e["event"] == "realtime_instructions_updated"][-1]
        self.assertEqual(updated["expression_intent_characters"], len("用户想事情时安静等待"))
        self.assertEqual(updated["expression_notes_characters"], len("桌面右前方，不触碰用户"))
        self.assertEqual(updated["expression_tone_characters"], len("轻声、放慢"))

        # Switching body mid-call keeps the shared intent and swaps notes + tone to Go2.
        before_switch = len(self.cloud.of("session.update"))
        switched = await self.command("switch", body="go2", **{"continue": False})
        self.assertEqual(switched.status, 200)
        await until(lambda: live.body == "go2" and live.ready and len(self.cloud.of("session.update")) > before_switch)
        go2_instructions = self.cloud.of("session.update")[-1]["session"]["instructions"]
        self.assertIn("当前身体：Go2", go2_instructions)
        self.assertIn("用户想事情时安静等待", go2_instructions)
        self.assertIn("侧前方一臂距离停步", go2_instructions)
        self.assertIn("简短平稳", go2_instructions)
        self.assertNotIn("桌面右前方，不触碰用户", go2_instructions)
        self.assertNotIn("轻声、放慢", go2_instructions)

        # Ending rehearsal clears intent, notes and tone from the live session immediately.
        before_end = len(self.cloud.of("session.update"))
        ended = await self.client.post("/api/workshop/studio", headers={"X-WOZ-Token": "test-token"}, json={
            "action": "rehearsal", "active": False})
        self.assertEqual(ended.status, 200)
        await until(lambda: len(self.cloud.of("session.update")) > before_end)
        cleared = self.cloud.of("session.update")[-1]["session"]["instructions"]
        self.assertNotIn("用户想事情时安静等待", cleared)
        self.assertNotIn("侧前方一臂距离停步", cleared)
        self.assertNotIn("简短平稳", cleared)

    async def test_intent_only_rehearsal_before_call_reaches_initial_realtime_session(self):
        response = await self.client.post("/api/workshop/studio", headers={"X-WOZ-Token": "test-token"}, json={
            "action": "rehearsal", "active": True,
            "design": {"name": "欢迎回来", "intent": "用户刚回到桌前时表达欢迎",
                       "bodies": {"reachy": {"clips": [], "sounds": [], "notes": "", "tone": ""},
                                  "go2": {"clips": [], "sounds": [], "notes": "", "tone": ""}}}})
        self.assertEqual(response.status, 200, await response.text())
        await self.ws.send_json({"type": "start"})
        live = self.controller.live
        await until(lambda: live.ready)
        instructions = self.cloud.of("session.update")[-1]["session"]["instructions"]
        self.assertIn("当前身体：Reachy Mini", instructions)
        self.assertIn("用户刚回到桌前时表达欢迎", instructions)
        self.assertIn("情景背景", instructions)
        self.assertNotIn("工作坊小组为这个身体设计的语气", instructions)
        started = [e for e in self.controller.events if e["event"] == "realtime_call_started"][-1]
        self.assertEqual(started["expression_intent_characters"], len("用户刚回到桌前时表达欢迎"))
        self.assertNotIn("expression_tone_characters", started)

    async def test_live_session_describes_only_the_current_bodys_available_gesture_catalog(self):
        await self.ws.send_json({"type": "start"})
        live = self.controller.live
        await until(lambda: live.ready)
        mini_session = self.cloud.of("session.update")[-1]["session"]
        self.assertIn("动作能力（Reachy Mini）：", mini_session["instructions"])
        self.assertIn("点头", mini_session["instructions"])
        self.assertNotIn("伸展身体", mini_session["instructions"])
        self.assertNotIn("tools", mini_session)
        self.assertIsNone(live.motion_preset)

        self.controller.memory.add("user", "我们聊聊片头", "reachy", "realtime_asr")
        response = await self.command("switch", body="go2", **{"continue": True})
        self.assertEqual(response.status, 200)
        await until(lambda: live.body == "go2" and live.ready)
        go2_session = self.cloud.of("session.update")[-1]["session"]
        self.assertIn("动作能力（Go2）：", go2_session["instructions"])
        self.assertIn("伸展身体", go2_session["instructions"])
        self.assertIn("前脚比划", go2_session["instructions"])
        self.assertIn("刨地", go2_session["instructions"])
        self.assertIn("抬前脚摆动", go2_session["instructions"])
        self.assertNotIn("点头", go2_session["instructions"])
        self.assertNotIn("扭动身体", go2_session["instructions"])
        for gesture in ("原地转体", "前后俯仰", "左右摆身"):
            self.assertIn(gesture, go2_session["instructions"])
        self.assertIn("我们聊聊片头", go2_session["instructions"])
        self.assertIsNone(live.motion_preset)

    async def test_context_only_call_ignores_legacy_motion_options_and_handoff_presets(self):
        await self.ws.send_json({"type": "start", "motion_context_only": True})
        live = self.controller.live
        await until(lambda: live.ready)
        await live.set_options({"motion_preset": "simple_nod"})
        response = await self.command("switch", body="go2", motion_preset="simple_nod")
        self.assertEqual(response.status, 200)
        await until(lambda: live.body == "go2" and live.ready)
        self.assertIsNone(live.motion_preset)

    async def test_global_stop_can_cancel_stalled_cloud_upgrade(self):
        self.settings.save({"realtime_url": self.cloud_url("stalled")})
        await self.ws.send_json({"type": "start"})
        await asyncio.wait_for(self.upgrade_received.wait(), 2)
        try:
            response = await asyncio.wait_for(self.command("stop"), 1)
            self.assertEqual(response.status, 200)
            self.assertFalse(self.controller.live.active)
        except asyncio.TimeoutError:
            self.fail("Global stop was blocked by the realtime cloud upgrade")
        finally:
            self.release_upgrade.set()

    async def test_page_unload_keeps_the_call_until_its_socket_closes(self):
        await self.ws.send_json({"type": "start"})
        live = self.controller.live
        await until(lambda: live.ready)
        while (await self.ws.receive_json(timeout=2)).get("phase") != "listening":
            pass
        second_tab = await self.client.ws_connect("/live")
        await second_tab.send_json({"type": "hello", "token": "test-token"})
        self.assertEqual((await second_tab.receive_json())["type"], "error")
        await second_tab.close()

        response = await self.command("stop", page_unload=True)
        self.assertEqual(response.status, 200)
        self.assertTrue(live.active)

        await self.ws.close()
        await until(lambda: not live.active and live.notify is None)
        replacement = await self.client.ws_connect("/live")
        await replacement.send_json({"type": "hello", "token": "test-token"})
        self.assertFalse((await replacement.receive_json())["active"])
        await replacement.close()

    async def test_legacy_sequence_cannot_run_during_a_live_call(self):
        await self.ws.send_json({"type": "start"})
        await until(lambda: self.controller.live.ready)
        response = await self.client.post("/api/workshop/motion",
                                          json={"action": "run", "steps": [{"type": "wait", "seconds": 1}]},
                                          headers={"X-WOZ-Token": "test-token"})
        self.assertEqual(response.status, 400)
        self.assertTrue(self.controller.live.active)

    async def test_edit_ends_cloud_conversation_before_changing_transcript(self):
        turn = self.controller.memory.add("user", "修正前", "reachy", "keyboard")
        await self.ws.send_json({"type": "start"})
        await until(lambda: self.controller.live.ready)
        response = await self.command("edit", turn_id=turn.id, text="修正后")
        self.assertEqual(response.status, 200)
        self.assertFalse(self.controller.live.active)
        self.assertEqual(self.controller.memory.get(turn.id).text, "修正后")
