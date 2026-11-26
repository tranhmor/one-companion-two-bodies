"""One console for both bodies: what each body can do right now, plus say / move actions.

The operator's console buttons and a future agent (taking over the wizard's role) share
the same two calls, so anything the agent does is something a person could also click:

    GET  /api/workshop/console  -> capabilities(): bodies, voice routes, motion links and
                                   every gesture with whether it is allowed now, and why not
    POST /api/workshop/console  -> act({"say": "...", "motion": "...", "body": "...",
                                        "actor": "operator" | "agent"})

Each hardware Go2 dispatch uses an official SDK action and a single-use permit.
The runner records completion evidence per dispatch.
"""
import asyncio
import contextlib
import time

from .go2_catalog import (GO2_CATEGORIES, GO2_DEFAULTS, GO2_MOVE_STEPS, GO2_POSE_KEYFRAMES,
                          GO2_POSES, GO2_PRESETS, GO2_RECOMMENDED)
from .mini_catalog import (MINI_ACTIONS, MINI_CATEGORIES, MINI_DEFAULTS, MINI_RECOMMENDED, PRESETS)
from .response_actions import GO2_MEANINGS, MINI_MEANINGS
from .workshop import BODIES

BODY_NAMES = {"reachy": "Mini", "go2": "Go2"}
GO2_EMOJI = {"stretch": "🙆", "squat": "🏋️", "bow": "🧧", "heart": "🫶", "sway": "〰️",
             "twist": "💃", "handshake": "🤝"}
PROBE_SECONDS = 3.0


class ConsoleActions:
    def __init__(self, controller, motion, live=None):
        self.controller, self.motion, self.live = controller, motion, live
        self.daemon_probe = {"at": 0.0, "ok": None, "reason": None}
        self.probe_lock = asyncio.Lock()

    # ---------------------------------------------------------------- state
    async def _reachy_daemon(self):
        """Is the Reachy control service there for gestures? Cached; never moves anything."""
        async with self.probe_lock:
            if time.monotonic() - self.daemon_probe["at"] < PROBE_SECONDS:
                return self.daemon_probe["ok"], self.daemon_probe["reason"]
            ok, reason = False, None
            try:
                status = await asyncio.wait_for(self.motion.request("GET", "daemon/status"), 2)
                if not isinstance(status, dict) or status.get("state") != "running" or status.get("error"):
                    reason = "Reachy 本机服务未在运行：请在 Reachy Mini Control 中连接机器人"
                elif status.get("simulation_enabled") or status.get("mockup_sim_enabled"):
                    reason = "Reachy 本机服务处于模拟模式，实机不会动"
                else:
                    ok = True
            except Exception:  # timeout, refused connection, HTTP error: all mean "not there"
                reason = "Reachy 本机服务未响应：请打开 Reachy Mini Control 并连接 USB／Lite"
            self.daemon_probe = {"at": time.monotonic(), "ok": ok, "reason": reason}
            return ok, reason

    def _voice(self, body, device):
        c = self.controller
        if c.simulation(body):
            return {"route": "computer", "ready": True, "label": "电脑模拟：声音来自这台电脑"}
        if not device or not device.get("connected"):
            return {"route": "none", "ready": False, "label": "未连接：到“设备”页连接后才会出声"}
        cfg = device.get("config") or {}
        if body == "reachy":
            if cfg.get("audio_path") == "usb":
                name = (device.get("output_device") or {}).get("name") or "Reachy Mini Audio"
                return {"route": "usb", "ready": True, "label": "Mini 机身扬声器（USB：" + name + "）"}
            return {"route": "daemon", "ready": True, "label": "Mini 本机服务文件播放（兼容）"}
        if cfg.get("audio_path") == "speaker":
            return {"route": "speaker", "ready": True, "label": "本机音箱：" + (cfg.get("speaker") or "")}
        return {"route": "webrtc", "ready": True, "label": "Go2 机身喇叭（WebRTC）"}

    async def _link(self, body, device):
        c = self.controller
        if c.simulation(body):
            return {"kind": "preview", "ready": True, "label": "电脑模拟：不发送实机动作"}
        if body == "reachy":
            ok, reason = await self._reachy_daemon()
            return {"kind": "daemon", "ready": bool(ok),
                    "label": "Reachy 本机服务已就绪" if ok else reason}
        bodies = c.bodies
        if getattr(bodies, "go2_motion_link", lambda: False)():
            return {"kind": "webrtc", "ready": True, "label": "Go2 动作链路已连接（WebRTC）"}
        if device and device.get("connected") and (device.get("config") or {}).get("audio_path") == "speaker":
            return {"kind": "none", "ready": False,
                    "label": "声音走本机音箱、未连机器狗：在“设备”页勾选“同时连接机器狗以发送动作”"}
        return {"kind": "none", "ready": False, "label": "Go2 未连接：到“设备”页连接后才能发动作"}

    def _gesture(self, body, preset, link_ready):
        """(status, reason) for one gesture. status: ready | needs_permission | blocked |
        unavailable. Explicit checks first, then the runner's own preflight."""
        c, m = self.controller, self.motion
        hardware = not c.simulation(body)
        if body == "go2" and GO2_PRESETS[preset]["api_id"] is None:
            return "unavailable", "此动作没有对应的 Unitree 官方 SDK 指令"
        if c.body != body:
            return "blocked", "先切换到 " + BODY_NAMES[body]
        if m.task and not m.task.done():
            return "blocked", "动作或编排进行中，请等它结束或先停止"
        if m.go2_waiting:
            return "blocked", "上一个 Go2 动作等待现场确认"
        if hardware and not link_ready:
            return "blocked", "动作链路未就绪"
        if hardware and body == "go2" and GO2_PRESETS[preset].get("mapping") == "move" and not getattr(m, "go2_move_allowed", False):
            return "blocked", "微步移动需先确认场地空旷并打开「允许 Go2 微步位移」开关"
        if hardware and body == "reachy" and not m.armed and not m.auto_permit:
            return "needs_permission", "需要现场允许本场 Mini 实机动作"
        if hardware and body == "go2" and not m.auto_permit and not (m.go2_armed and m.go2_arm_preset == preset):
            return "needs_permission", "Go2 每个动作都要现场单独允许一次"
        try:
            m.preflight_preset(body, preset)
        except ValueError as exc:
            return "blocked", str(exc)
        return "ready", None

    async def capabilities(self):
        c, m = self.controller, self.motion
        devices = c.bodies.snapshot() if hasattr(c.bodies, "snapshot") else {}
        result = {}
        for body in BODIES:
            device = devices.get(body)
            voice = self._voice(body, device)
            link = await self._link(body, device)
            if body == "reachy":
                catalog = [(key, PRESETS[key][0], action["label"], MINI_MEANINGS.get(key, ("", ""))[1],
                            action["seconds"], "official") for key, action in MINI_ACTIONS.items()]
                featured = set(m.mini_featured)
            else:
                catalog = [(key, GO2_EMOJI.get(key, "🐕"), info["label"], GO2_MEANINGS.get(key, ""),
                            info.get("seconds"), info["mapping"])
                           for key, info in GO2_PRESETS.items()]
                featured = set(getattr(m, "go2_featured", GO2_DEFAULTS))
            gestures = []
            for key, emoji, label, meaning, seconds, mapping in catalog:
                status, reason = self._gesture(body, key, link["ready"])
                entry = {"id": key, "emoji": emoji, "label": label, "meaning": meaning,
                         "featured": key in featured,
                         "seconds": seconds, "mapping": mapping, "status": status, "reason": reason}
                if body == "go2":
                    info = GO2_PRESETS[key]
                    entry["sdk"] = info["sdk"]
                    entry["category"] = info["category"]
                    entry["icon"] = info.get("icon", "paw")
                    entry["neutral_label"] = info["label"]
                    entry["detail"] = info.get("detail", meaning)
                    entry["parts"] = info.get("parts", "")
                    entry["tier"] = info.get("tier", "verified")
                    entry["risk"] = info.get("risk", "safe")
                    entry["risk_label"] = info.get("risk_label", "")
                    entry["agent_allowed"] = info.get("agent_allowed", True)
                    entry["agent_block_reason"] = info.get("agent_block_reason", "")
                    if key in GO2_POSE_KEYFRAMES:
                        entry["keyframes"] = GO2_POSE_KEYFRAMES[key]
                    if key in GO2_MOVE_STEPS:
                        entry["move"] = GO2_MOVE_STEPS[key]
                else:
                    action = MINI_ACTIONS[key]
                    entry["category"] = action["category"]
                    entry["icon"] = action.get("icon", "nod")
                    entry["neutral_label"] = action.get("neutral_label", label)
                    entry["detail"] = action.get("detail", meaning)
                    entry["parts"] = action.get("parts", "")
                    entry["spans"] = action.get("spans", {})
                    entry["library"] = action.get("library", "emotions")
                    entry["risk"] = "safe"
                    entry["risk_label"] = ""
                    entry["agent_allowed"] = True
                    entry["agent_block_reason"] = ""
                gestures.append(entry)
            result[body] = {
                "name": BODY_NAMES[body], "current": c.body == body,
                "output_mode": c.body_mode(body),
                "ready": bool(c.bodies.ready(body)), "voice": voice, "motion_link": link,
                "permission": ({"armed": m.armed} if body == "reachy" else
                               {"armed_preset": m.go2_arm_preset if m.go2_armed else None,
                                "awaiting_observation": m.go2_waiting,
                                "last_preset": m.go2_last_preset}),
                "categories": MINI_CATEGORIES if body == "reachy" else GO2_CATEGORIES,
                "recommended": list(MINI_RECOMMENDED if body == "reachy" else GO2_RECOMMENDED),
                "defaults": list(MINI_DEFAULTS if body == "reachy" else GO2_DEFAULTS),
                "gestures": gestures}
            result[body]["call_permission"] = bool(self.live and body in self.live.action_agent.grants)
        live = self.live.snapshot() if self.live else {"active": False}
        return {"current_body": c.body, "output_mode": c.output_mode(),
                "body_modes": c.body_modes(),
                "state": c.state, "mode": c.mode, "error": c.error,
                "session": bool(c.logfile), "live_call": {"active": live.get("active", False),
                                                           "body": live.get("body")},
                "motion": {"status": m.status, "error": m.error, "busy": bool(m.task and not m.task.done()),
                           "kind": m.kind, "control": m.control, "auto_permit": m.auto_permit,
                           "go2_move_allowed": getattr(m, "go2_move_allowed", False),
                           "agent_allowed": getattr(m, "agent_allowed", True)},
                "last_action": self._last_action(),
                "agent_note": self.live.action_agent.note if self.live else "",
                "bodies": result}

    LAST_ACTION_EVENTS = {"motion_accepted", "motion_preview_started",
                          "go2_motion_sent", "go2_motion_preview", "go2_pose_started"}

    def _last_action(self):
        """The latest motion dispatch or preview, independent of physical completion."""
        for event in reversed(self.controller.events):
            name = event.get("event")
            if name not in self.LAST_ACTION_EVENTS:
                continue
            return {"preset": event["preset"], "body": event["body"],
                    "actor": event.get("actor", "operator"), "event": name, "utc": event["utc"]}
        return None

    # -------------------------------------------------------------- actions
    @staticmethod
    def _parse(data):
        if not isinstance(data, dict):
            raise ValueError("请求须为对象")
        unknown = set(data) - {"say", "motion", "body", "actor", "allow_go2_once"}
        if unknown:
            raise ValueError("未知字段：" + "、".join(sorted(unknown)))
        actor = data.get("actor", "operator")
        if actor not in ("operator", "agent"):
            raise ValueError("actor 只能是 operator 或 agent")
        body = data.get("body")
        if body is not None and body not in BODIES:
            raise ValueError("请选择 Reachy 或 Go2")
        say = data.get("say")
        if say is not None:
            if not isinstance(say, str) or not say.strip():
                raise ValueError("要说的话不能为空")
            if len(say.strip()) > 500:
                raise ValueError("一句话最多 500 字")
            say = say.strip()
        motion = data.get("motion") or None
        if motion is not None and not isinstance(motion, str):
            raise ValueError("动作无效")
        if not say and not motion:
            raise ValueError("请给出要说的话或要做的动作")
        allow_once = data.get("allow_go2_once", False)
        if type(allow_once) is not bool:
            raise ValueError("单次许可须为布尔值")
        if allow_once and (actor != "operator" or body != "go2" or not motion):
            raise ValueError("单次许可需由现场操作者指定 Go2 动作")
        return actor, body, say, motion, allow_once

    async def act(self, data, end_live):
        """say / move / say+move on a body; switches first when the body is not current.

        Everything is checked before the first side effect: an unknown or unpermitted
        gesture leaves the body, the voice and the call exactly as they were.
        """
        actor, body, say, motion, allow_once = self._parse(data)
        c, m = self.controller, self.motion
        body = body or c.body
        if body is None:
            raise ValueError("当前没有身体：请先建立场次并选择身体")
        if allow_once:
            m.require_control(actor)
            if c.body != "go2":
                raise ValueError("请先切到 Go2")
            m.arm_go2(motion)
        try:
            return await self._execute(actor, body, say, motion, allow_once, end_live)
        except (Exception, asyncio.CancelledError):
            if allow_once:
                m.go2_armed = False
            raise

    async def _execute(self, actor, body, say, motion, allow_once, end_live):
        c, m = self.controller, self.motion
        if motion:
            m.require_control(actor)
            catalog = PRESETS if body == "reachy" else GO2_PRESETS
            if motion not in catalog:
                raise ValueError("该身体没有这个动作：" + motion)
            if actor == "agent" and body == "reachy":
                m.require_mini_featured(motion)
            m.preflight_preset(body, motion)
        if body != c.body and not c.bodies.ready(body):
            raise ValueError(BODY_NAMES[body] + " 未就绪：请先在“设备”页连接")
        switched = False
        if body != c.body:
            await end_live("console_switch")
            await m.stop(disarm=not motion)  # same rule as the switch button
            await c.switch(body, False)
            switched = True
        request = None
        if say:
            await end_live("console_say")  # a fixed line takes the output from a call
            if motion or not m.allows_independent_voice():
                await m.stop()
            request = await c.speak(say, "agent" if actor == "agent" else "woz")
            if motion:
                await m.follow_reply(request, motion, actor=actor, revoke_unused_go2_grant=allow_once)
        else:
            step = {"type": "move" if body == "reachy" else "go2_move", "preset": motion}
            await m.start([step], independent=True, actor=actor, revoke_unused_go2_grant=allow_once)
        with contextlib.suppress(RuntimeError):
            c.emit("console_act", actor=actor, target_body=body, switched=switched,
                   said=bool(say), gesture=motion, request_id=request,
                   auto_permitted=bool(m.auto_permit and motion and not c.simulation(body)))
        return {"ok": True, "body": body, "switched": switched, "request_id": request}
