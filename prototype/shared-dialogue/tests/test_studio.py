"""Behavior studio: versions, validation, research records and robot runs on fake bodies.

Real controller, body router, motion runner and HTTP server; fake speakers, a fake Reachy
control service and a fake Go2 data channel whose telemetry moves and then settles.
No hardware, no network, no paid calls.
"""
import asyncio
import csv
import io
import json
import math
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from aiohttp.test_utils import TestClient, TestServer

from test_console import FakeBody, FakeDaemon
from test_realtime import until
from test_workshop import FakeProvider, FakeSpeech
from woz.body_router import BodyRouter
from woz.providers import ProviderSettings
from woz.studio import Studio, StudioStore, body_seconds, catalog, clean_design
from woz.workshop import WorkshopController
from woz.workshop_server import create_workshop_app

TOKEN = "test-token"


def design(**bodies):
    base = {"name": "我听见啦", "intent": "被呼唤时，表示已经注意到对方",
            "bodies": {"reachy": {"clips": [], "sounds": [], "notes": ""},
                       "go2": {"clips": [], "sounds": [], "notes": ""}}}
    for body, value in bodies.items():
        base["bodies"][body].update(value)
    return base


class LivePubSub:
    """Go2 data channel: answers sport requests and streams sport state like the dog.

    An official gesture lowers the body for a moment, then it stands still again; Euler
    requests tilt the reported attitude, so a custom pose must come back to neutral to settle.
    """

    def __init__(self):
        self.subscriptions, self.requests = {}, []
        self.moving_until, self.rpy, self.timer = 0.0, [0.0, 0.0, 0.0], None

    def _sample(self):
        loop = asyncio.get_running_loop()
        moving = loop.time() < self.moving_until
        return {"data": {"body_height": 0.26 if moving else 0.32, "velocity": [0.0, 0.0, 0.0],
                         "yaw_speed": 0.0, "mode": 1, "error_code": 0,
                         "imu_state": {"rpy": list(self.rpy)}, "foot_speed_body": [0.0] * 12}}

    def subscribe(self, topic, callback):
        self.subscriptions[topic] = callback
        loop = asyncio.get_running_loop()

        def tick():
            handler = self.subscriptions.get(topic)
            if handler is None:
                return
            handler(self._sample())
            self.timer = loop.call_later(0.05, tick)
        self.timer = loop.call_later(0.02, tick)

    def unsubscribe(self, topic):
        self.subscriptions.pop(topic, None)
        if self.timer:
            self.timer.cancel()

    async def publish_request_new(self, topic, payload):
        self.requests.append(payload)
        parameter = json.loads(payload["parameter"]) if payload["parameter"] else {}
        if payload["api_id"] == 1007:
            self.rpy = [parameter.get("x", 0.0), parameter.get("y", 0.0), parameter.get("z", 0.0)]
        elif payload["api_id"] != 1002:
            self.moving_until = asyncio.get_running_loop().time() + 0.3
        return {"data": {"header": {"status": {"code": 0}}}}


class StudioDaemon(FakeDaemon):
    """Adds the goto route that custom Mini poses use."""

    async def __call__(self, method, route, body=None):
        if route == "move/goto":
            self.calls.append((method, route))
            return {"uuid": "goto-%d" % len(self.calls)}
        return await super().__call__(method, route, body)


class StudioGo2(FakeBody):
    def __init__(self, emit):
        super().__init__(emit)
        self.pubsub = LivePubSub()
        self.transport = SimpleNamespace(connected=True, conn=SimpleNamespace(
            datachannel=SimpleNamespace(pub_sub=self.pubsub)))


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = StudioStore(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_needs_a_team_an_intent_and_some_content(self):
        with self.assertRaises(ValueError):
            self.store.save(design(reachy={"clips": [{"kind": "pause", "seconds": 1}]}))
        self.store.set_team({"group": "g1", "members": "p01, P02，p01"})
        self.assertEqual(self.store.team, {"group": "G1", "members": ["P01", "P02"]})
        with self.assertRaises(ValueError):
            self.store.save({**design(), "intent": ""})
        with self.assertRaises(ValueError):
            self.store.save(design())  # nothing to do on either body
        saved = self.store.save(design(go2={"notes": "站在侧前方一臂距离"}))
        self.assertEqual(saved["version"], 1)

    def test_every_save_is_a_new_version_and_the_library_keeps_history(self):
        self.store.set_team({"group": "G1", "members": ["P01"]})
        first = self.store.save(design(reachy={"clips": [{"kind": "gesture", "preset": "simple_nod"}]}))
        second = self.store.save(design(reachy={"clips": [{"kind": "gesture", "preset": "simple_nod", "repeat": 2}]}),
                                 design_id=first["id"], note="多点一次头", saved_by="researcher")
        self.assertEqual((second["id"], second["version"]), (first["id"], 2))
        self.store.set_team({"group": "G2", "members": ["P04"]})
        third = self.store.save(design(go2={"clips": [{"kind": "gesture", "preset": "stretch"}]}),
                                design_id=first["id"])
        self.assertEqual((third["group"], third["owners"]), ("G1", ["P01"]))  # ownership stays with the first save
        reloaded = StudioStore(self.temp.name)
        [item] = reloaded.library()
        self.assertEqual(item["version"], 3)
        self.assertEqual([h["version"] for h in item["history"]], [1, 2, 3])
        self.assertEqual(item["history"][1]["change_note"], "多点一次头")
        self.assertEqual(reloaded.get(first["id"], 1)["bodies"]["reachy"]["clips"][0]["repeat"], 1)
        reloaded.archive(first["id"])
        self.assertEqual(reloaded.library(), [])
        self.assertEqual(len(reloaded.versions), 3)  # archived, never deleted

    def test_only_real_capabilities_are_accepted(self):
        bad = [
            {"kind": "gesture", "preset": "not_a_real_preset"},     # unknown preset
            {"kind": "gesture", "preset": "simple_nod", "repeat": 5},
            {"kind": "gesture", "preset": "simple_nod", "speed": 2},  # presets play as recorded: ignored, see below
            {"kind": "pause", "seconds": 20},
            {"kind": "pose", "frames": [{"pitch": 30, "seconds": 1}]},  # beyond ±25°
            {"kind": "pose", "frames": [{"pitch": 5, "seconds": 9}]},
            {"kind": "pose", "frames": []},
            {"kind": "dance"},
        ]
        for clip in bad:
            if "speed" in clip:
                cleaned = clean_design(design(reachy={"clips": [clip]}))
                self.assertNotIn("speed", cleaned["bodies"]["reachy"]["clips"][0])
                continue
            with self.assertRaises(ValueError, msg=clip):
                clean_design(design(reachy={"clips": [clip]}))
        with self.assertRaises(ValueError):  # Go2 tilt stays inside the tested ±12°
            clean_design(design(go2={"clips": [{"kind": "pose", "frames": [{"roll": 20, "seconds": 1}]}]}))
        with self.assertRaises(ValueError):
            clean_design(design(go2={"sounds": [{"sound": "siren", "at": 0}]}))
        pose = clean_design(design(go2={"clips": [{"kind": "pose", "frames": [{"pitch": 8, "height": 5, "seconds": 1}]}]}))
        self.assertNotIn("height", pose["bodies"]["go2"]["clips"][0]["frames"][0])  # untested axis dropped

    def test_idea_blocks_and_sound_anchors_survive_cleaning(self):
        plan = clean_design(design(reachy={
            "clips": [{"id": "a1", "kind": "gesture", "preset": "simple_nod"},
                      {"id": "i1", "kind": "pause", "seconds": 1.5, "idea": "眼睛亮一下", "needs": "human"},
                      {"id": "p1", "kind": "pause", "seconds": 1, "needs": "human"}],
            "sounds": [{"sound": "soft", "at": 1.2, "anchor": "a1", "edge": "end"},
                       {"sound": "soft", "at": 0, "anchor": "gone", "edge": "end"}]}))["bodies"]["reachy"]
        idea, pause = plan["clips"][1], plan["clips"][2]
        self.assertEqual((idea["idea"], idea["needs"], idea["seconds"]), ("眼睛亮一下", "human", 1.5))
        self.assertNotIn("idea", pause)
        self.assertNotIn("needs", pause)
        late, early = sorted(plan["sounds"], key=lambda s: -s["at"])
        self.assertEqual((late["anchor"], late["edge"], late["at"]), ("a1", "end", 1.2))
        self.assertNotIn("anchor", early)  # anchors to missing blocks are dropped, ``at`` still plays
        with self.assertRaises(ValueError):
            clean_design(design(reachy={"clips": [{"kind": "pause", "seconds": 1, "idea": "x" * 400}]}))

    def test_duration_counts_repeats_speed_rest_and_late_sounds(self):
        plan = clean_design(design(reachy={"clips": [
            {"kind": "gesture", "preset": "simple_nod", "repeat": 2},
            {"kind": "pause", "seconds": 1},
            {"kind": "pose", "frames": [{"pitch": 10, "seconds": 1}, {"pitch": -10, "seconds": 1}], "speed": 2}],
            "sounds": [{"sound": "soft", "at": 30}]}))
        self.assertAlmostEqual(body_seconds("reachy", plan["bodies"]["reachy"]), 30.35)
        plan["bodies"]["reachy"]["sounds"] = []
        self.assertAlmostEqual(body_seconds("reachy", plan["bodies"]["reachy"]), 1.82 * 2 + 1 + 1 + 0.6)

    def test_go2_templates_save_as_editable_poses_and_accept_speed_changes(self):
        templates = catalog()["go2_pose_templates"]
        self.assertEqual([item["id"] for item in templates], ["pitch", "sway", "twist", "lean"])
        self.store.set_team({"group": "TEST", "members": []})
        clips = [{"kind": "pose", "name": item["name"], "frames": item["frames"], "speed": 1.25}
                 for item in templates]
        clips[0]["frames"][0]["pitch"] = 7
        saved = self.store.save(design(go2={"clips": clips}))
        plan = self.store.get(saved["id"], saved["version"])["bodies"]["go2"]
        self.assertEqual(plan["clips"][0]["frames"][0]["pitch"], 7)
        self.assertEqual([clip["speed"] for clip in plan["clips"]], [1.25] * 4)
        self.assertLess(body_seconds("go2", plan), body_seconds("go2", {
            **plan, "clips": [{**clip, "speed": 1} for clip in plan["clips"]],
        }))

    def test_go2_robot_check_rejects_angles_that_exceed_limits_after_scaling(self):
        controller = SimpleNamespace(simulation=lambda body: False, body="go2",
                                     bodies=SimpleNamespace(ready=lambda body: True))
        studio = SimpleNamespace(controller=controller)
        for pitch in (8, -8):
            clip = {"kind": "pose", "frames": [{"pitch": pitch, "seconds": 1}], "amplitude": 1.25}
            plan = clean_design(design(go2={"clips": [clip]}))
            self.assertEqual(Studio.robot_check(studio, "go2", plan), plan["bodies"]["go2"])
            clip["amplitude"] = 1.5
            with self.assertRaisesRegex(ValueError, "实机角度超出"):
                Studio.robot_check(studio, "go2", clean_design(design(go2={"clips": [clip]})))

    def test_two_parameter_cards_resolve_to_scaled_frames_for_each_body(self):
        cards = catalog()["motion_cards"]
        for body, examples in cards.items():
            self.assertEqual(len(examples), 4)
            for card in examples:
                clip = {"kind": "pose", "template": card["id"], "angle": 10, "speed": .75,
                        "frames": [{"pitch": 170, "seconds": .1}], "amplitude": 100}
                plan = clean_design(design(**{body: {"clips": [clip]}}))
                resolved = plan["bodies"][body]["clips"][0]
                self.assertEqual((resolved["angle"], resolved["speed"], resolved["amplitude"]), (10, .75, 1))
                self.assertEqual(resolved["frames"][0][card["axis"]], card["frames"][0][card["axis"]] * 10)
                controller = SimpleNamespace(simulation=lambda body: False, body=body,
                                             bodies=SimpleNamespace(ready=lambda body: True))
                self.assertEqual(Studio.robot_check(SimpleNamespace(controller=controller), body, plan),
                                 plan["bodies"][body])
        for changes in ({"angle": 31}, {"angle": 9}, {"speed": .7}, {"speed": 2.05}):
            with self.assertRaises(ValueError):
                clean_design(design(go2={"clips": [{"kind": "pose", "template": "pitch",
                                                   "angle": 10, "speed": 1, **changes}]}))

    def test_go2_thirty_degree_card_can_be_saved_but_cannot_dispatch(self):
        self.store.set_team({"group": "TEST", "members": []})
        clip = {"kind": "pose", "template": "pitch", "angle": 30, "speed": 2}
        saved = self.store.save(design(go2={"clips": [clip]}))
        self.assertEqual(saved["bodies"]["go2"]["clips"][0]["angle"], 30)
        controller = SimpleNamespace(simulation=lambda body: False, body="go2",
                                     bodies=SimpleNamespace(ready=lambda body: True))
        with self.assertRaisesRegex(ValueError, "实机上限为 20°"):
            Studio.robot_check(SimpleNamespace(controller=controller), "go2", saved)

    def test_exports_keep_owners_versions_and_guard_spreadsheet_formulas(self):
        self.store.set_team({"group": "G1", "members": ["P01", "P02"]})
        self.store.save({**design(reachy={"clips": [{"kind": "gesture", "preset": "simple_nod"}]}),
                         "name": "=HYPERLINK(1)"})
        rows = list(csv.reader(io.StringIO(self.store.export_csv().lstrip("﻿"))))
        self.assertEqual(rows[1][:5], ["方案版本", "G1", "P01 P02", rows[1][3], "1"])
        self.assertTrue(rows[1][5].startswith("'="))
        data = json.loads(self.store.export_json())
        self.assertEqual(data["designs"][0]["owners"], ["P01", "P02"])


class StudioServerBase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        runtime = self.data / "workshop"
        self.router = BodyRouter(runtime, {"reachy": FakeBody, "go2": StudioGo2})
        self.controller = WorkshopController(runtime, FakeProvider(), FakeSpeech(self.data), self.router)
        app = create_workshop_app(Path(__file__).resolve().parents[1], TOKEN, self.data, self.controller,
                                  ProviderSettings(runtime / "providers.private.json"), mac_panel=True)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.motion = self.controller.live.motion
        self.daemon = StudioDaemon()
        self.motion.request = self.daemon

    async def post(self, path, data):
        return await self.client.post("/api/workshop/" + path, json=data, headers={"X-WOZ-Token": TOKEN})

    async def studio(self, **data):
        response = await self.post("studio", data)
        return response.status, await response.json()

    async def state(self):
        response = await self.client.get("/api/workshop/studio", headers={"X-WOZ-Token": TOKEN})
        return await response.json()

    async def hardware(self, team=True):
        for body in ("reachy", "go2"):
            await self.router.connect(body, {})
            await self.router.tasks[body]
        await self.controller.set_output("hardware")
        await self.post("command", {"action": "new", "group": "G1"})
        if team:
            await self.studio(action="team", team={"group": "G1", "members": "P01 P02"})

    async def finished(self):
        await until(lambda: self.motion.task is None or self.motion.task.done(), timeout=10)
        return (await self.state())["run"]

    def runs(self):
        path = self.data / "workshop" / "studio" / "runs.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]



class StudioServerTests(StudioServerBase):
    async def test_needs_the_token(self):
        self.assertEqual((await self.client.get("/api/workshop/studio")).status, 403)
        self.assertEqual((await self.client.post("/api/workshop/studio", json={"action": "team"})).status, 403)
        self.assertEqual((await self.client.get("/api/workshop/studio/sound/soft")).status, 403)

    async def test_catalog_offers_the_workshop_selection_with_factual_names(self):
        state = await self.state()
        mini = [item["label"] for item in state["catalog"]["gestures"]["reachy"]]
        go2 = [item["label"] for item in state["catalog"]["gestures"]["go2"]]
        self.assertEqual(len(mini), 104)
        self.assertEqual(len(go2), 26)
        self.assertEqual(mini[:4], ["点头", "歪头摆动", "轻快摆动", "连续舞动"])
        labels = mini + go2
        for emotional in ("生气", "开心", "委屈", "睡觉", "伸懒腰", "暴怒", "害怕", "难过"):
            for label in labels:
                self.assertNotIn(emotional, label)
        self.assertEqual([axis["key"] for axis in state["catalog"]["axes"]["go2"]], ["pitch", "roll", "yaw"])
        self.assertEqual(len(state["catalog"]["sounds"]), 9)

    async def test_sound_files_are_short_valid_wavs(self):
        for sid in ("rise", "double", "low_double"):
            response = await self.client.get(f"/api/workshop/studio/sound/{sid}", headers={"X-WOZ-Token": TOKEN})
            self.assertEqual(response.status, 200, sid)
            body = await response.read()
            self.assertEqual(body[:4], b"RIFF")
        missing = await self.client.get("/api/workshop/studio/sound/siren", headers={"X-WOZ-Token": TOKEN})
        self.assertEqual(missing.status, 400)

    async def test_screen_previews_are_logged_with_the_draft_and_the_conversation_moment(self):
        await self.post("command", {"action": "new", "group": "G1"})
        await self.studio(action="team", team={"group": "G1", "members": ["P01"]})
        draft = design(reachy={"clips": [{"kind": "gesture", "preset": "simple_nod"}]})
        status, started = await self.studio(action="preview", phase="started", body="reachy", design=draft,
                                            trigger_text="我叫了它一声")
        self.assertEqual(status, 200, started)
        status, _ = await self.studio(action="preview", phase="completed", body="reachy", run_id=started["run_id"])
        self.assertEqual(status, 200)
        [run] = self.runs()
        self.assertEqual((run["mode"], run["status"], run["draft"], run["trigger_text"]),
                         ("screen", "completed", True, "我叫了它一声"))
        self.assertEqual(run["owners"], ["P01"])
        events = [event["event"] for event in self.controller.events]
        self.assertIn("studio_run_started", events)
        self.assertIn("studio_run_ended", events)

    async def test_robot_run_needs_hardware_the_current_body_and_a_permit(self):
        draft = design(reachy={"clips": [{"kind": "gesture", "preset": "simple_nod"}]})
        await self.post("command", {"action": "new", "group": "G1"})
        status, body = await self.studio(action="run", body="reachy", design=draft, permit=True)
        self.assertEqual(status, 400)
        self.assertIn("电脑排练", body["error"])
        await self.hardware()
        status, body = await self.studio(action="run", body="reachy", design=draft)
        self.assertEqual(status, 400)  # no permit
        status, body = await self.studio(action="run", body="go2", design=design(go2={"clips": [
            {"kind": "gesture", "preset": "stretch"}]}), permit=True)
        self.assertEqual(status, 400)
        self.assertIn("先切换到 Go2", body["error"])
        self.assertEqual(self.daemon.plays(), [])

    async def test_mini_run_plays_repeats_poses_pauses_and_sounds_in_order(self):
        await self.hardware()
        draft = design(reachy={"clips": [
            {"kind": "gesture", "preset": "simple_nod", "repeat": 2},
            {"kind": "pause", "seconds": 0.1},
            {"kind": "pose", "name": "抬头看", "frames": [{"pitch": 20, "yaw": 10, "roll": 5, "left": 30,
                                                          "right": -30, "body_yaw": 15, "seconds": 0.2}],
             "amplitude": 0.5, "speed": 2}],
            "sounds": [{"sound": "soft", "at": 0}]})
        status, body = await self.studio(action="run", body="reachy", design=draft, permit=True,
                                         actor="researcher", trigger_text="它叫我")
        self.assertEqual(status, 200, body)
        self.assertEqual(self.motion.control, "woz")  # the permit switched gestures to manual
        run = await self.finished()
        self.assertEqual(run["status"], "completed", run)
        plays = self.daemon.plays()
        self.assertEqual(len(plays), 2)
        gotos = [call for call in self.daemon.calls if call[1] == "move/goto"]
        self.assertEqual(len(gotos), 2)  # the pose and the return to rest
        [record] = self.runs()
        self.assertEqual((record["mode"], record["actor"], record["status"]), ("robot", "researcher", "completed"))
        self.assertEqual(len(self.router.adapters["reachy"].played), 1)  # the sound, on the Mini speaker

    async def test_mini_pose_sends_radians_with_the_documented_signs(self):
        await self.hardware()
        bodies = []
        daemon = self.daemon

        async def capture(method, route, body=None):
            if route == "move/goto":
                bodies.append(body)
            return await daemon(method, route, body)
        self.motion.request = capture
        draft = design(reachy={"clips": [{"kind": "pose", "frames": [
            {"pitch": 20, "yaw": 10, "roll": 5, "left": 30, "right": -30, "body_yaw": 15, "seconds": 0.4}],
            "amplitude": 0.5, "speed": 2, "return_to_rest": False}]})
        status, body = await self.studio(action="run", body="reachy", design=draft, permit=True)
        self.assertEqual(status, 200, body)
        await self.finished()
        [goto] = bodies
        self.assertAlmostEqual(goto["head_pose"]["pitch"], -math.radians(10), places=3)  # 抬头 = negative pitch
        self.assertAlmostEqual(goto["head_pose"]["yaw"], -math.radians(5), places=3)     # user's left = robot's right
        self.assertAlmostEqual(goto["head_pose"]["roll"], math.radians(2.5), places=3)
        self.assertAlmostEqual(goto["body_yaw"], -math.radians(7.5), places=3)
        # [robot right antenna, robot left antenna] = [the one on the user's left, the one on the user's right]
        self.assertEqual(goto["antennas"], [round(math.radians(15), 4), round(math.radians(-15), 4)])
        self.assertAlmostEqual(goto["duration"], 0.2)

    async def test_go2_run_waits_for_settled_telemetry_between_gestures(self):
        await self.hardware()
        await self.post("command", {"action": "switch", "body": "go2"})
        draft = design(go2={"clips": [{"kind": "gesture", "preset": "handshake"},
                                      {"kind": "pause", "seconds": 0.1},
                                      {"kind": "gesture", "preset": "heart"}]})
        status, body = await self.studio(action="run", body="go2", design=draft, permit=True)
        self.assertEqual(status, 200, body)
        run = await self.finished()
        self.assertEqual(run["status"], "completed", run)
        sent = [r["api_id"] for r in self.router.adapters["go2"].pubsub.requests]
        self.assertEqual(sent, [1016, 1036])
        self.assertFalse(self.motion.go2_waiting)
        settled = [e for e in self.controller.events if e["event"] == "go2_sequence_settled"]
        self.assertEqual(len(settled), 2)

    async def test_go2_custom_pose_steps_through_euler_and_returns_to_neutral(self):
        await self.hardware()
        await self.post("command", {"action": "switch", "body": "go2"})
        draft = design(go2={"clips": [{"kind": "pose", "frames": [{"pitch": 8, "roll": -6, "yaw": 4, "seconds": 0.2}],
                                       "return_to_rest": True}]})
        status, body = await self.studio(action="run", body="go2", design=draft, permit=True)
        self.assertEqual(status, 200, body)
        run = await self.finished()
        self.assertEqual(run["status"], "completed", run)
        requests = self.router.adapters["go2"].pubsub.requests
        self.assertEqual(requests[0]["api_id"], 1002)
        euler = [json.loads(r["parameter"]) for r in requests if r["api_id"] == 1007]
        peak = min(euler, key=lambda p: p["y"])
        self.assertAlmostEqual(peak["y"], -math.radians(8), places=3)  # 前端抬起 = negative pitch
        self.assertAlmostEqual(peak["x"], math.radians(-6), places=3)
        self.assertEqual(euler[-1], {"x": 0.0, "y": 0.0, "z": 0.0})
        self.assertFalse(self.motion.go2_waiting)

    async def test_go2_expanded_presets_run_keyframes_stances_and_gated_micro_steps(self):
        await self.hardware()
        await self.post("command", {"action": "switch", "body": "go2"})
        # 1) Verified-envelope Euler keyframe preset
        self.motion.sleep = lambda _s: asyncio.sleep(0)
        status, body = await self.studio(
            action="run", body="go2",
            design=design(go2={"clips": [{"kind": "gesture", "preset": "dip_hold"}]}), permit=True)
        self.assertEqual(status, 200, body)
        run = await self.finished()
        self.assertEqual(run["status"], "completed", run)
        requests = self.router.adapters["go2"].pubsub.requests
        self.assertEqual(requests[0]["api_id"], 1002)
        euler = [json.loads(r["parameter"]) for r in requests if r["api_id"] == 1007]
        self.assertTrue(any(p["y"] > 0.1 for p in euler))  # pitch -9° => positive y rad
        self.assertEqual(euler[-1], {"x": 0.0, "y": 0.0, "z": 0.0})

        # 2) Paired stance preset always sends enter + recover APIs
        requests.clear()
        status, body = await self.studio(
            action="run", body="go2",
            design=design(go2={"clips": [{"kind": "gesture", "preset": "sit_hold"}]}), permit=True)
        self.assertEqual(status, 200, body)
        run = await self.finished()
        self.assertEqual(run["status"], "completed", run)
        self.assertEqual([r["api_id"] for r in requests], [1009, 1010])

        # 3) Bounded micro-step refused until open-space lock is unlocked
        requests.clear()
        status, body = await self.studio(
            action="run", body="go2",
            design=design(go2={"clips": [{"kind": "gesture", "preset": "turn_left"}]}), permit=True)
        self.assertEqual(status, 400)
        self.assertIn("允许 Go2 微步位移", body["error"])
        self.assertEqual(requests, [])

        # Unlock micro-steps and verify heading shift still settles cleanly after StopMove
        unlock = await self.post("motion", {"action": "go2_move_allowed", "enabled": True})
        self.assertEqual(unlock.status, 200, await unlock.text())
        self.router.adapters["go2"].pubsub.rpy = [0.0, 0.0, 0.44]  # simulated yaw after turning
        status, body = await self.studio(
            action="run", body="go2",
            design=design(go2={"clips": [{"kind": "gesture", "preset": "turn_left"}]}), permit=True)
        self.assertEqual(status, 200, body)
        run = await self.finished()
        self.assertEqual(run["status"], "completed", run)
        api_ids = [r["api_id"] for r in requests]
        self.assertIn(1008, api_ids)
        self.assertEqual(api_ids[-3:], [1003, 1003, 1003])

    async def test_too_many_go2_steps_are_refused_before_anything_moves(self):
        await self.hardware()
        await self.post("command", {"action": "switch", "body": "go2"})
        clips = [{"kind": "gesture", "preset": "handshake"}] * 5
        status, body = await self.studio(action="run", body="go2", design=design(go2={"clips": clips}), permit=True)
        self.assertEqual(status, 400)
        self.assertEqual(self.router.adapters["go2"].pubsub.requests, [])

    async def test_stop_cancels_the_rest_and_talking_does_not(self):
        await self.hardware()
        draft = design(reachy={"clips": [{"kind": "pause", "seconds": 0.4}, {"kind": "gesture", "preset": "simple_nod"},
                                         {"kind": "pause", "seconds": 5}]})
        status, body = await self.studio(action="run", body="reachy", design=draft, permit=True)
        self.assertEqual(status, 200, body)
        response = await self.post("command", {"action": "input", "text": "我们接着聊"})
        self.assertEqual(response.status, 200)
        await until(lambda: self.daemon.plays(), timeout=5)  # the expression went on while the agent replied
        status, _ = await self.studio(action="stop")
        self.assertEqual(status, 200)
        run = await self.finished()
        self.assertEqual(run["status"], "stopped")
        self.assertEqual(self.runs()[-1]["status"], "stopped")

    async def test_saved_versions_run_by_id_and_are_named_in_the_record(self):
        await self.hardware()
        status, saved = await self.studio(action="save", design=design(reachy={"clips": [
            {"kind": "gesture", "preset": "head_tilt_roll"}]}))
        self.assertEqual(status, 200, saved)
        design_id = saved["design"]["id"]
        status, _ = await self.studio(action="save", design_id=design_id, note="改成点头",
                                      design=design(reachy={"clips": [{"kind": "gesture", "preset": "simple_nod"}]}))
        self.assertEqual(status, 200)
        status, body = await self.studio(action="run", body="reachy", design_id=design_id, version=1, permit=True)
        self.assertEqual(status, 200, body)
        await self.finished()
        self.assertTrue(self.daemon.plays()[0].endswith("/head_tilt_roll"))
        record = self.runs()[-1]
        self.assertEqual((record["design_id"], record["version"], record["draft"]), (design_id, 1, False))
        library = (await self.state())["library"]
        self.assertEqual([h["version"] for h in library[0]["history"]], [1, 2])
        response = await self.client.get("/api/workshop/studio/export?format=csv", headers={"X-WOZ-Token": TOKEN})
        text = (await response.read()).decode("utf-8")
        self.assertIn("演绎记录", text)
        self.assertIn("改成点头", text)


class WorkshopDesignFieldsTests(StudioServerBase):
    """2026-11-25: tone for the dialogue model, reasons, key moments, partial re-runs, poses, frozen Agent."""

    async def test_rehearsal_hands_the_bodys_tone_to_the_dialogue_model_and_ending_clears_it(self):
        await self.post("command", {"action": "new", "group": "G1"})
        await self.studio(action="team", team={"group": "G1", "members": "P01"})
        draft = design(
            reachy={"tone": "轻声、慢一点，带点好奇", "notes": "桌面右前方，朝向用户"},
            go2={"tone": "简短平稳", "notes": "停在侧前方一臂距离"},
        )
        status, body = await self.studio(action="rehearsal", active=True, design=draft)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["rehearsal"]["intent"], "被呼唤时，表示已经注意到对方")
        self.assertEqual(body["rehearsal"]["notes"]["reachy"], "桌面右前方，朝向用户")
        self.assertEqual(body["rehearsal"]["tones"]["reachy"], "轻声、慢一点，带点好奇")
        response = await self.post("command", {"action": "input", "text": "你好呀"})
        self.assertEqual(response.status, 200)
        await until(lambda: self.controller.providers.contexts)
        system = self.controller.providers.contexts[-1][0]["content"]
        self.assertIn("被呼唤时，表示已经注意到对方", system)
        self.assertIn("桌面右前方，朝向用户", system)
        self.assertIn("轻声、慢一点，带点好奇", system)
        self.assertIn("台词仍根据当前对话生成", system)
        self.assertNotIn("简短平稳", system)  # only the current body's tone
        self.assertNotIn("停在侧前方一臂距离", system)  # only the current body's notes
        requested = [e for e in self.controller.events if e["event"] == "model_requested"][-1]
        self.assertEqual(requested["expression_intent_characters"], len("被呼唤时，表示已经注意到对方"))
        self.assertEqual(requested["expression_notes_characters"], len("桌面右前方，朝向用户"))
        self.assertEqual(requested["expression_tone_characters"], len("轻声、慢一点，带点好奇"))
        await until(lambda: self.controller.state == "ready", timeout=5)
        status, _ = await self.studio(action="rehearsal", active=False)
        self.assertEqual(status, 200)
        self.assertIsNone(self.controller.expression)
        ctx = self.controller.expression_context("reachy")
        prompt = self.controller.memory.system_prompt("Mini", False, ctx["tone"],
                                                      intent=ctx["intent"], notes=ctx["notes"])
        self.assertNotIn("工作坊小组", prompt)
        self.assertNotIn("被呼唤时", prompt)
        self.assertNotIn("桌面右前方", prompt)
        events = [e["event"] for e in self.controller.events]
        self.assertIn("studio_rehearsal_started", events)
        self.assertIn("studio_rehearsal_ended", events)

    async def test_reasons_tone_and_change_kind_are_saved_and_exported(self):
        self.store = StudioStore(self.data / "x")
        self.store.set_team({"group": "G2", "members": "P04"})
        first = self.store.save({**design(go2={"tone": "平稳", "clips": [
            {"kind": "gesture", "preset": "stretch", "key_note": "让用户知道它准备好了"}]}),
            "continuity": "两边都先停一下", "alternatives": "转身面向用户：步行中挡路"})
        second = self.store.save(design(go2={"clips": [{"kind": "pause", "seconds": 1}]}), design_id=first["id"],
                                 note="Go2 动作在现场不稳定", change_kind="technical")
        self.assertEqual(first["change_kind"], "design")
        self.assertEqual(second["change_kind"], "technical")
        self.assertEqual(first["bodies"]["go2"]["clips"][0]["key_note"], "让用户知道它准备好了")
        with self.assertRaises(ValueError):
            self.store.save(design(go2={"notes": "x"}), design_id=first["id"], change_kind="other")
        rows = list(csv.reader(io.StringIO(self.store.export_csv().lstrip("﻿"))))
        header = rows[0]
        for column in ("修改类型", "Mini 语气", "Go2 语气", "联系、差异与理由", "备选方案", "从第几段开始"):
            self.assertIn(column, header)
        v1, v2 = rows[1], rows[2]
        self.assertEqual(v1[header.index("Go2 语气")], "平稳")
        self.assertEqual(v1[header.index("联系、差异与理由")], "两边都先停一下")
        self.assertEqual(v2[header.index("修改类型")], "技术替代")
        self.assertEqual(self.store.library()[0]["history"][1]["change_kind"], "technical")

    async def test_partial_rerun_starts_at_a_clip_and_is_recorded(self):
        await self.hardware()
        draft = design(reachy={"clips": [{"kind": "gesture", "preset": "head_tilt_roll"},
                                         {"kind": "gesture", "preset": "simple_nod"}],
                               "sounds": [{"sound": "soft", "at": 0}]})
        status, body = await self.studio(action="run", body="reachy", design=draft, permit=True, from_clip=1)
        self.assertEqual(status, 200, body)
        run = await self.finished()
        self.assertEqual(run["status"], "completed", run)
        plays = self.daemon.plays()
        self.assertEqual(len(plays), 1)
        self.assertTrue(plays[0].endswith("/simple_nod"))
        self.assertEqual(self.router.adapters["reachy"].played, [])  # the sound before the cut is dropped
        self.assertEqual(self.runs()[-1]["from_clip"], 1)
        status, body = await self.studio(action="run", body="reachy", design=draft, permit=True, from_clip=5)
        self.assertEqual(status, 400)

    async def test_custom_poses_are_kept_per_group_on_the_server(self):
        pose = {"name": "抬头看", "frames": [{"pitch": 10, "seconds": 0.5}]}
        status, body = await self.studio(action="keep_pose", body="reachy", pose=pose)
        self.assertEqual(status, 400)  # needs a group first
        await self.studio(action="team", team={"group": "G1", "members": "P01"})
        status, body = await self.studio(action="keep_pose", body="reachy", pose=pose)
        self.assertEqual(status, 200, body)
        self.assertEqual([p["name"] for p in (await self.state())["poses"]], ["抬头看"])
        await self.studio(action="team", team={"group": "G2", "members": "P04"})
        self.assertEqual((await self.state())["poses"], [])
        await self.studio(action="team", team={"group": "G1", "members": "P01"})
        self.assertEqual(len(StudioStore(self.data / "workshop").group_poses()), 1)
        status, _ = await self.studio(action="drop_pose", pose_id=body["pose"]["id"])
        self.assertEqual(status, 200)
        self.assertEqual((await self.state())["poses"], [])

    async def test_agent_motion_is_frozen_by_default(self):
        self.assertEqual(self.motion.control, "woz")
        self.assertFalse(self.motion.agent_allowed)
        await self.hardware()
        for request in ({"action": "control", "mode": "agent"},
                        {"action": "call_permission", "body": "reachy", "enabled": True}):
            response = await self.post("motion", request)
            self.assertEqual(response.status, 400, request)
            self.assertIn("冻结", (await response.json())["error"])
        self.assertFalse(self.controller.live.action_agent.enabled())


class HybridAndAutoPermitTests(StudioServerBase):
    """Per-body hardware/preview mode (Mini hardware + Go2 simulation) and topbar auto-permit."""

    async def test_two_card_programs_execute_on_their_bodies_in_one_scene(self):
        await self.hardware()
        session = self.controller.memory.session_id
        draft = design(
            reachy={"clips": [{"kind": "pose", "template": "simple_nod", "angle": 10, "speed": .75}]},
            go2={"clips": [{"kind": "pose", "template": "pitch", "angle": 20, "speed": .75}]},
        )
        enabled, _ = await self.studio(action="rehearsal", active=True, design=draft)
        self.assertEqual(enabled, 200)
        for body in ("reachy", "go2"):
            switched = await self.post("command", {"action": "switch", "body": body, "continue": False})
            self.assertEqual(switched.status, 200, await switched.text())
            status, result = await self.studio(action="run", body=body, design=draft, permit=True)
            self.assertEqual(status, 200, result)
            run = await self.finished()
            self.assertEqual((run["body"], run["mode"], run["status"]), (body, "robot", "completed"))
        self.assertEqual(self.controller.memory.session_id, session)
        self.assertEqual(sum(route == "move/goto" for _, route in self.daemon.calls), 3)
        requests = self.router.adapters["go2"].pubsub.requests
        pitch = [json.loads(r["parameter"])["y"] for r in requests if r["api_id"] == 1007]
        self.assertAlmostEqual(max(pitch), math.radians(10), places=3)
        self.assertAlmostEqual(min(pitch), -math.radians(10), places=3)
        self.assertEqual(pitch[-1], 0)

    async def test_hybrid_mode_runs_mini_on_hardware_and_simulates_go2_without_connection(self):
        await self.router.connect("reachy", {})
        await self.router.tasks["reachy"]
        # Only Mini is hardware; Go2 stays in computer simulation and is never connected.
        response = await self.post("command", {"action": "output", "body": "reachy", "mode": "hardware"})
        self.assertEqual(response.status, 200, await response.text())
        self.assertEqual(self.router.mode, "mixed")
        self.assertEqual(self.controller.body_modes(), {"reachy": "hardware", "go2": "preview"})
        self.assertTrue(self.router.ready("reachy"))
        self.assertTrue(self.router.ready("go2"))

        await self.post("command", {"action": "new", "group": "HYB"})
        await self.studio(action="team", team={"group": "HYB", "members": "P01"})

        # Speech on Mini goes to hardware adapter; switching to disconnected Go2 succeeds and plays in preview.
        mini_reply = await self.post("command", {"action": "input", "text": "先和 Mini 聊"})
        self.assertEqual(mini_reply.status, 200)
        await self.controller.pending
        self.assertEqual(len(self.router.adapters["reachy"].played), 1)
        self.assertFalse(self.controller.simulation())

        switched = await self.post("command", {"action": "switch", "body": "go2", "continue": True})
        self.assertEqual(switched.status, 200, await switched.text())
        await self.controller.pending
        self.assertEqual(self.controller.body, "go2")
        self.assertTrue(self.controller.simulation())
        self.assertEqual(self.controller.memory.turns[-1].delivery, "ready")

        # Console shows Mini as hardware and Go2 as preview ready.
        caps = await (await self.client.get("/api/workshop/console", headers={"X-WOZ-Token": TOKEN})).json()
        self.assertEqual(caps["output_mode"], "mixed")
        self.assertEqual(caps["bodies"]["reachy"]["output_mode"], "hardware")
        self.assertEqual(caps["bodies"]["go2"]["output_mode"], "preview")
        go2_stretch = next(g for g in caps["bodies"]["go2"]["gestures"] if g["id"] == "stretch")
        self.assertEqual(go2_stretch["status"], "ready")

        # Switching a body with a prior hardware connection fault to preview clears the stale fault.
        self.router.states["go2"] = {"state": "fault", "error": "Failed to receive initial public key response."}
        clear = await self.post("command", {"action": "output", "body": "go2", "mode": "preview"})
        self.assertEqual(clear.status, 200, await clear.text())
        self.assertEqual(self.router.states["go2"], {"state": "disconnected", "error": None})

        # Studio: Go2 robot run is refused because Go2 is simulated; switching back to Mini runs on Mini hardware.
        go2_draft = design(go2={"clips": [{"kind": "gesture", "preset": "stretch"}]})
        status, body = await self.studio(action="run", body="go2", design=go2_draft, permit=True)
        self.assertEqual(status, 400)
        self.assertIn("模拟", body["error"])

        await self.post("command", {"action": "switch", "body": "reachy"})
        mini_draft = design(reachy={"clips": [{"kind": "gesture", "preset": "simple_nod"}]})
        status, body = await self.studio(action="run", body="reachy", design=mini_draft, permit=True)
        self.assertEqual(status, 200, body)
        run = await self.finished()
        self.assertEqual(run["status"], "completed")
        self.assertEqual(len(self.daemon.plays()), 1)

    async def test_auto_permit_skips_dialogs_while_keeping_go2_telemetry_settle(self):
        await self.hardware()
        # Default: manual permit required.
        mini_draft = design(reachy={"clips": [{"kind": "gesture", "preset": "simple_nod"}]})
        status, _ = await self.studio(action="run", body="reachy", design=mini_draft)
        self.assertEqual(status, 400)

        # Turn on auto_permit.
        toggle = await self.post("motion", {"action": "auto_permit", "enabled": True})
        self.assertEqual(toggle.status, 200, await toggle.text())
        self.assertTrue((await toggle.json())["auto_permit"])
        ws_state = await (await self.client.get("/api/workshop/state", headers={"X-WOZ-Token": TOKEN})).json()
        self.assertTrue(ws_state["auto_permit"])

        # Studio runs Mini without explicit permit=True and records auto_permitted=True.
        status, body = await self.studio(action="run", body="reachy", design=mini_draft)
        self.assertEqual(status, 200, body)
        run = await self.finished()
        self.assertEqual(run["status"], "completed")
        self.assertTrue(self.runs()[-1]["auto_permitted"])

        # Console runs Mini after a body switch without re-arming.
        await self.post("command", {"action": "switch", "body": "go2"})
        await self.post("command", {"action": "switch", "body": "reachy"})
        res = await self.post("console", {"motion": "simple_nod"})
        self.assertEqual(res.status, 200, await res.text())
        await self.finished()
        self.assertEqual(len(self.daemon.plays()), 2)

        # Console runs Go2 without allow_go2_once, AND settles via telemetry so go2_waiting auto-clears.
        await self.post("command", {"action": "switch", "body": "go2"})
        caps = await (await self.client.get("/api/workshop/console", headers={"X-WOZ-Token": TOKEN})).json()
        go2_stretch = next(g for g in caps["bodies"]["go2"]["gestures"] if g["id"] == "stretch")
        self.assertEqual(go2_stretch["status"], "ready")
        res = await self.post("console", {"motion": "stretch"})
        self.assertEqual(res.status, 200, await res.text())
        await self.finished()
        self.assertFalse(self.motion.go2_waiting)
        self.assertTrue(any(e["event"] == "go2_sequence_settled" for e in self.controller.events))

        # Turn off auto_permit: manual confirmation is enforced again.
        toggle_off = await self.post("motion", {"action": "auto_permit", "enabled": False})
        self.assertEqual(toggle_off.status, 200)
        await self.post("command", {"action": "switch", "body": "reachy"})
        status, _ = await self.studio(action="run", body="reachy", design=mini_draft)
        self.assertEqual(status, 400)
        self.assertEqual((await self.post("console", {"motion": "simple_nod"})).status, 400)


class SingleModelStudioAgentTests(StudioServerBase):
    """Single-model Qwen3.8 Realtime Agent using user-designed Studio expressions + high-risk isolation."""

    async def test_risk_tags_and_design_safety_audit_separate_blocked_actions(self):
        from woz.studio import evaluate_design_for_agent
        state = await self.state()
        go2 = {g["id"]: g for g in state["catalog"]["gestures"]["go2"]}
        # Stationary verified gestures (including stretch / handshake / heart / bow) are safe for Agent
        for safe_id in ("stretch", "handshake", "heart", "bow", "squat", "sway", "twist", "dip_hold", "tilt_hold"):
            self.assertEqual(go2[safe_id]["risk"], "safe", safe_id)
            self.assertTrue(go2[safe_id]["agent_allowed"], safe_id)
        # Locomotion, multi-beat dances, and sit/lie stance drops are high_risk and blocked for hardware Agent
        for risky_id in ("dance1", "dance2", "sit_hold", "lie_hold",
                         "step_forward", "step_back", "step_left", "step_right", "turn_left", "turn_right"):
            self.assertEqual(go2[risky_id]["risk"], "high_risk", risky_id)
            self.assertFalse(go2[risky_id]["agent_allowed"], risky_id)
        # Untested MCF gesture is blocked until field-verified
        self.assertEqual(go2["content"]["risk"], "untested")
        self.assertFalse(go2["content"]["agent_allowed"])

        risky_design = clean_design(design(
            reachy={"clips": [{"kind": "gesture", "preset": "simple_nod"}]},
            go2={"clips": [{"kind": "gesture", "preset": "step_forward"}, {"kind": "gesture", "preset": "dance1"}]}))
        hw_check = evaluate_design_for_agent("go2", risky_design, hardware=True)
        self.assertFalse(hw_check["ok"])
        self.assertFalse(hw_check["hardware_ok"])
        self.assertTrue(hw_check["preview_ok"])
        self.assertTrue(hw_check["high_risk"])
        self.assertEqual([b["preset"] for b in hw_check["blocked_items"]], ["step_forward", "dance1"])
        # Preview mode still lets participants test it safely on screen
        pv_check = evaluate_design_for_agent("go2", risky_design, hardware=False)
        self.assertTrue(pv_check["ok"])

        # Preview-only 30-degree Go2 card is also blocked for hardware Agent
        card_design = clean_design(design(go2={"clips": [{"kind": "pose", "template": "pitch", "angle": 30, "speed": 1}]}))
        card_check = evaluate_design_for_agent("go2", card_design, hardware=True)
        self.assertFalse(card_check["hardware_ok"])
        self.assertTrue(any("实机上限" in r for r in card_check["reasons"]))

    async def test_single_model_agent_mode_runs_studio_designs_without_deepseek_and_blocks_high_risk(self):
        from aiohttp import web
        from test_realtime import FakeCloud
        from woz.studio import StudioStore

        # Preview mode: participant can toggle Agent mode directly on the page
        await self.post("command", {"action": "new", "group": "G1"})
        await self.studio(action="team", team={"group": "G1", "members": "P01"})
        status, safe_saved = await self.studio(
            action="save",
            design={**design(
                reachy={"clips": [{"kind": "gesture", "preset": "simple_nod"}], "sounds": [{"sound": "soft", "at": 0}]},
                go2={"clips": [{"kind": "gesture", "preset": "handshake"}]}),
                "name": "我听见啦", "intent": "用户叫我名字或打招呼时回应"})
        self.assertEqual(status, 200, safe_saved)
        safe_id = safe_saved["design"]["id"]

        status, risky_saved = await self.studio(
            action="save",
            design={**design(
                reachy={"clips": [{"kind": "gesture", "preset": "cheerful1"}]},
                go2={"clips": [{"kind": "gesture", "preset": "step_forward"}]}),
                "name": "上前迎接", "intent": "用户说走过来的时候"})
        self.assertEqual(status, 200, risky_saved)
        risky_id = risky_saved["design"]["id"]

        # Participant can enable Agent mode in preview
        status, body = await self.studio(action="agent_mode", enabled=True, actor="participant")
        self.assertEqual(status, 200, body)
        self.assertTrue(body["agent"]["mode"])

        # Toggling individual design persists across StudioStore reload
        status, body = await self.studio(action="agent_design", design_id=safe_id, enabled=False)
        self.assertEqual(status, 200, body)
        self.assertFalse(StudioStore(self.data / "workshop").is_agent_enabled(safe_id))
        status, _ = await self.studio(action="agent_design", design_id=safe_id, enabled=True)
        self.assertEqual(status, 200)

        # Turn off, switch to hardware: participant cannot turn on hardware Agent mode, researcher can
        await self.studio(action="agent_mode", enabled=False, actor="participant")
        await self.hardware(team=False)
        status, err = await self.studio(action="agent_mode", enabled=True, actor="participant")
        self.assertEqual(status, 400)
        self.assertIn("研究人员", err["error"])
        status, body = await self.studio(action="agent_mode", enabled=True, actor="researcher")
        self.assertEqual(status, 200, body)

        # On hardware Go2: safe design is eligible, high-risk design is pulled out into excluded with clear reason
        go2_rep = body["agent"]["by_body"]["go2"]
        self.assertEqual([e["id"] for e in go2_rep["eligible"]], [safe_id])
        self.assertEqual([e["id"] for e in go2_rep["excluded"]], [risky_id])
        self.assertTrue(go2_rep["excluded"][0]["high_risk"])
        self.assertTrue(any("小步前进" in r for r in go2_rep["excluded"][0]["reasons"]))
        self.assertEqual(len(go2_rep["blocked_actions"]), 11)

        # Real WebSocket live call with ONLY Qwen3.8 Realtime (NO DeepSeek key!)
        cloud = FakeCloud()
        cloud_app = web.Application()
        cloud_app.router.add_get("/realtime", cloud.handler)
        async with TestServer(cloud_app) as server:
            # Configure ONLY qwen_key + qwen3.8-omni-flash-realtime (explicitly empty deepseek_key)
            cfg_res = await self.post("settings", {
                "qwen_key": "fake-qwen-only",
                "deepseek_key": "",
                "realtime_model": "qwen3.8-omni-flash-realtime",
                "realtime_url": f"ws://127.0.0.1:{server.port}/realtime",
            })
            self.assertEqual(cfg_res.status, 200, await cfg_res.text())
            await self.post("command", {"action": "switch", "body": "go2"})
            async with self.client.ws_connect("/live") as ws:
                await ws.send_json({"type": "hello", "token": TOKEN})
                self.assertEqual((await ws.receive_json(timeout=3))["type"], "status")
                await ws.send_json({"type": "start"})
                live = self.controller.live
                await until(lambda: live.ready)

                # Verify session.update registered trigger_expression with ONLY safe_id (NOT risky_id!)
                session = cloud.of("session.update")[-1]["session"]
                tool = session["tools"][0]["function"]
                self.assertEqual(tool["name"], "trigger_expression")
                self.assertEqual(tool["parameters"]["properties"]["expression_id"]["enum"], [safe_id])

                # Attempting to invoke excluded high-risk design is rejected deterministically
                await cloud.send({"type": "input_audio_buffer.speech_started", "item_id": "turn1"})
                await cloud.send({"type": "input_audio_buffer.speech_stopped", "item_id": "turn1"})
                await cloud.send({"type": "conversation.item.input_audio_transcription.completed",
                                  "item_id": "turn1", "transcript": "走过来吧"})
                await cloud.send({"type": "response.created", "response": {"id": "r1"}})
                await cloud.send({"type": "response.function_call_arguments.done", "response_id": "r1",
                                  "call_id": "c1", "name": "trigger_expression",
                                  "arguments": json.dumps({"expression_id": risky_id})})
                await cloud.send({"type": "response.done", "response": {"id": "r1", "status": "completed"}})
                await until(lambda: bool(cloud.of("conversation.item.create")))
                self.assertIn("不可用", cloud.of("conversation.item.create")[-1]["item"]["output"])
                self.assertEqual(self.router.adapters["go2"].pubsub.requests, [])

                # Invoking safe design triggers Go2 hardware handshake once audio starts streaming
                import base64
                await cloud.send({"type": "input_audio_buffer.speech_started", "item_id": "turn2"})
                await cloud.send({"type": "input_audio_buffer.speech_stopped", "item_id": "turn2"})
                await cloud.send({"type": "conversation.item.input_audio_transcription.completed",
                                  "item_id": "turn2", "transcript": "你好呀小狗"})
                await cloud.send({"type": "response.created", "response": {"id": "r2"}})
                await cloud.send({"type": "response.function_call_arguments.done", "response_id": "r2",
                                  "call_id": "c2", "name": "trigger_expression",
                                  "arguments": json.dumps({"expression_id": safe_id})})
                await cloud.send({"type": "response.done", "response": {"id": "r2", "status": "completed"}})
                await until(lambda: live.action_agent.expression_id == safe_id)
                await cloud.send({"type": "response.created", "response": {"id": "r2_voice"}})
                await cloud.send({"type": "response.audio.delta", "response_id": "r2_voice",
                                  "delta": base64.b64encode(bytes(9600)).decode()})
                await until(lambda: live.source.streaming)
                live.source.render()
                await until(lambda: bool(self.router.adapters["go2"].pubsub.requests))
                await self.finished()
                sent_ids = [r["api_id"] for r in self.router.adapters["go2"].pubsub.requests]
                self.assertEqual(sent_ids, [1016])  # Go2 Hello (handshake)
                self.assertEqual(self.runs()[-1]["actor"], "agent")
                self.assertEqual(self.runs()[-1]["design_id"], safe_id)
                await ws.send_json({"type": "stop"})
                await until(lambda: not live.active)

    async def test_autonomy_levels_moments_and_l1_presence_safety(self):
        await self.post("command", {"action": "new", "group": "G1"})
        await self.studio(action="team", team={"group": "G1", "members": "P01"})

        # Invalid moment rejected
        bad_status, _ = await self.studio(
            action="save",
            design={**design(reachy={"clips": [{"kind": "gesture", "preset": "simple_nod"}]}),
                    "moment": "invalid_moment"})
        self.assertEqual(bad_status, 400)

        # Save user-authored listening cue on Mini and a high-risk idle design on Go2
        status, listen_saved = await self.studio(
            action="save",
            design={**design(reachy={"clips": [{"kind": "gesture", "preset": "simple_nod"}]}),
                    "name": "认真点头听", "intent": "用户在讲长句时轻点一下头", "moment": "listening"})
        self.assertEqual(status, 200, listen_saved)
        self.assertEqual(listen_saved["design"]["moment"], "listening")

        status, risky_idle = await self.studio(
            action="save",
            design={**design(go2={"clips": [{"kind": "gesture", "preset": "dance1"}]}),
                    "name": "待机跳舞", "intent": "安静时跳个舞", "moment": "idle"})
        self.assertEqual(status, 200, risky_idle)

        # Invalid proactive_seconds rejected; valid level + seconds accepted
        bad_sec, _ = await self.studio(action="agent_mode", level="proactive", proactive_seconds=3)
        self.assertEqual(bad_sec, 400)
        ok_status, body = await self.studio(action="agent_mode", level="presence", proactive_seconds=15, actor="participant")
        self.assertEqual(ok_status, 200, body)
        self.assertEqual(body["agent"]["level"], "presence")
        self.assertEqual(body["agent"]["proactive_seconds"], 15)

        # Switch to hardware & verify L1 uses user-authored safe listening design on Mini
        await self.hardware(team=False)
        studio = self.controller.live.studio
        studio.set_agent_mode(level="presence", actor="researcher")
        res_mini = await studio.run_autonomous_presence("reachy", "listening", enforce_cooldown=False)
        self.assertIsNotNone(res_mini)
        self.assertEqual(res_mini["source"], "authored_listening")
        self.assertEqual(res_mini["design"]["id"], listen_saved["design"]["id"])
        await self.finished()

        # On hardware Go2, high-risk 'idle' design (dance1) is skipped and built-in gentle Euler breathe runs instead
        await self.post("command", {"action": "switch", "body": "go2"})
        self.motion.sleep = lambda _s: asyncio.sleep(0)
        res_go2 = await studio.run_autonomous_presence("go2", "idle", enforce_cooldown=False)
        self.assertIsNotNone(res_go2)
        self.assertEqual(res_go2["source"], "builtin_idle")
        await self.finished()
        sent_ids = [r["api_id"] for r in self.router.adapters["go2"].pubsub.requests]
        self.assertIn(1007, sent_ids)
        self.assertNotIn(1022, sent_ids)  # Dance1 never sent!

    async def test_l1_backchannel_thinking_and_l2_proactive_silence_checkin(self):
        from unittest.mock import patch
        from aiohttp import web
        from test_realtime import FakeCloud

        await self.post("command", {"action": "new", "group": "G1"})
        await self.studio(action="team", team={"group": "G1", "members": "P01"})
        status, _ = await self.studio(
            action="save",
            design={**design(reachy={"clips": [{"kind": "gesture", "preset": "simple_nod"}]}),
                    "name": "轻轻回应", "intent": "陪伴用户或安静关心", "moment": "idle"})
        self.assertEqual(status, 200)
        status, body = await self.studio(action="agent_mode", level="proactive", proactive_seconds=15, actor="participant")
        self.assertEqual(status, 200, body)

        cloud = FakeCloud()
        cloud_app = web.Application()
        cloud_app.router.add_get("/realtime", cloud.handler)
        async with TestServer(cloud_app) as server:
            cfg = await self.post("settings", {
                "qwen_key": "fake-qwen-only", "deepseek_key": "",
                "realtime_model": "qwen3.8-omni-flash-realtime",
                "realtime_url": f"ws://127.0.0.1:{server.port}/realtime",
            })
            self.assertEqual(cfg.status, 200)
            with patch("woz.om1_call.BACKCHANNEL_SPEAK_SECONDS", 0.01), \
                 patch("woz.om1_call.THINKING_CUE_SECONDS", 0.01), \
                 patch("woz.studio.PRESENCE_COOLDOWN", {"reachy": 0.0, "go2": 0.0}):
                async with self.client.ws_connect("/live") as ws:
                    await ws.send_json({"type": "hello", "token": TOKEN})
                    self.assertEqual((await ws.receive_json(timeout=3))["type"], "status")
                    await ws.send_json({"type": "start"})
                    live = self.controller.live
                    await until(lambda: live.ready)

                    # 1) L1 listening backchannel fires autonomously while user is speaking
                    await cloud.send({"type": "input_audio_buffer.speech_started", "item_id": "u1"})
                    await asyncio.sleep(0.03)
                    await live.action_agent.tick_autonomy()
                    events = [e for e in self.controller.events if e["event"] == "studio_autonomous_presence"]
                    self.assertTrue(any(e["moment"] == "listening" for e in events))

                    # 2) L1 thinking micro-cue fires after speech_stopped before reply starts
                    await cloud.send({"type": "input_audio_buffer.speech_stopped", "item_id": "u1"})
                    await asyncio.sleep(0.03)
                    await live.action_agent.tick_autonomy()
                    events = [e for e in self.controller.events if e["event"] == "studio_autonomous_presence"]
                    self.assertTrue(any(e["moment"] == "thinking" for e in events))

                    # 3) L2 proactive silence check-in triggers Qwen3.8 without user speaking, max once
                    live.phase = "listening"
                    live.response = None
                    live.playback = None
                    live.studio.proactive_seconds = 0.01
                    live.action_agent.last_activity_at = 0.0
                    await live.action_agent.tick_autonomy()
                    await until(lambda: bool(cloud.of("response.create")))
                    self.assertEqual(len(cloud.of("response.create")), 1)
                    self.assertIn("自主在场观察", cloud.of("conversation.item.create")[-1]["item"]["content"][0]["text"])
                    self.assertEqual(live.action_agent.proactive_sent, 1)

                    # Staying silent does NOT spam a second proactive check-in (anti-nagging cap)
                    live.action_agent.last_activity_at = 0.0
                    await live.action_agent.tick_autonomy()
                    self.assertEqual(len(cloud.of("response.create")), 1)

                    # Saying "别动" pauses autonomy immediately
                    live.speech_item = "u2"
                    live.action_agent.reset_turn("u2", wait_for_transcript=True)
                    live.action_agent.observe("u2", "请先别动")
                    self.assertTrue(live.action_agent.paused)
                    self.assertFalse(live.action_agent.studio_agent_enabled())

                    await ws.send_json({"type": "stop"})
                    await until(lambda: not live.active)
