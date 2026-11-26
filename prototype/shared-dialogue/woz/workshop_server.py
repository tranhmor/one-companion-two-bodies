"""Separate workshop mode with explicit preview and body audio commands."""
import asyncio
import contextlib
import time
import csv
import io
from ipaddress import IPv4Address, IPv4Network
import json
import secrets
from pathlib import Path

from aiohttp import web

from .providers import ProviderSettings, Providers
from .workshop import WorkshopController
from .body_router import BodyRouter
from .motion_runner import MotionRunner
from .go2_catalog import SOURCES
from .realtime import LiveCall, supports_mini_gesture_tool
from .console import ConsoleActions
from .studio import Studio

WORKSHOP = web.AppKey("workshop_controller", WorkshopController)


LAN_NETWORKS = tuple(IPv4Network(subnet) for subnet in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8",
))


def is_lan_address(address):
    try:
        address = IPv4Address(address)
    except ValueError:
        return False
    return any(address in network for network in LAN_NETWORKS)


def create_workshop_app(root, token, data_dir, controller=None, settings=None, *, mac_panel=True,
                        agent_motion=False):
    """``agent_motion`` re-enables the Agent choosing gestures during a call (frozen for the
    2026-11 workshop: participants design the expressions, people decide when they happen).
    ``mac_panel`` is kept for old launchers; the control panel is the only page now."""
    root, runtime = Path(root), Path(data_dir) / "workshop"
    settings = settings or ProviderSettings(runtime / "providers.private.json")
    controller = controller or WorkshopController(runtime, Providers(settings), bodies=BodyRouter(runtime))

    motion = MotionRunner(controller, runtime, enforce_control=True)
    motion.agent_allowed = agent_motion
    motion.control = "agent" if agent_motion else "woz"
    studio = Studio(controller, motion, runtime)
    live = LiveCall(controller, settings, motion, studio=studio)
    controller.live = live
    console = ConsoleActions(controller, motion, live)
    operation_lock = asyncio.Lock()
    live_transition = None
    live_owner = None
    live_release = None
    LIVE_ENDS = {"stop", "pause", "new", "takeover", "manual", "output", "connect", "disconnect", "input", "reply", "edit"}

    def transitioning():
        return live_transition is not None and not live_transition.done()

    async def stop_live(reason):
        nonlocal live_transition
        if live_transition is not None:
            live_transition.cancel()
            await asyncio.gather(live_transition, return_exceptions=True)
            live_transition = None
        await live.end(reason)

    @web.middleware
    async def guard(request, handler):
        allowed_hosts = {"127.0.0.1", "localhost"}
        if token is None:
            peer = request.transport.get_extra_info("peername")
            local = request.transport.get_extra_info("sockname")
            if not peer or not local or not is_lan_address(peer[0]):
                raise web.HTTPForbidden()
            allowed_hosts.add(local[0])
        if request.host.split(":")[0] not in allowed_hosts:
            raise web.HTTPForbidden()
        origin = request.headers.get("Origin")
        if origin and origin != "http://" + request.host:
            raise web.HTTPForbidden()
        if token is None and (request.path.startswith("/api/") or request.path == "/live"):
            if request.headers.get("Sec-Fetch-Site") in {"cross-site", "same-site"}:
                raise web.HTTPForbidden()
        if token is not None and request.path.startswith("/api/") and not secrets.compare_digest(
                request.headers.get("X-WOZ-Token", ""), token):
            raise web.HTTPForbidden()
        try:
            response = await handler(request)
            if isinstance(response, web.WebSocketResponse):
                return response
        except ValueError as exc:
            response = web.json_response({"error": str(exc)}, status=400)
        except (RuntimeError, OSError):
            response = web.json_response({"error": "操作失败，请检查本机配置与运行日志"}, status=400)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "connect-src 'self'; media-src 'self' blob:; object-src 'none'; frame-ancestors 'none'")
        return response

    app = web.Application(middlewares=[guard], client_max_size=5 * 1024 * 1024)
    app[WORKSHOP] = controller

    async def panel(request):
        page = root / "static/workshop.html"
        if token is not None:
            return web.FileResponse(page)
        html = page.read_text(encoding="utf-8").replace("<html ", '<html data-lan-open="true" ', 1)
        return web.Response(text=html, content_type="text/html")

    async def retired(request):
        raise web.HTTPFound("/")

    async def assets(request):
        name = request.match_info["name"]
        if name not in {"workshop.js", "recording.js", "recording-worklet.js", "motion.js", "live.js", "live-worklet.js",
                        "panel.css", "ui.js", "stage.js", "voicewave.js", "chevron.svg", "console.js",
                        "action-library.js", "controller.js", "studio.js", "studio.css",
                        "three.module.min.js", "three.core.min.js"}:
            raise web.HTTPNotFound()
        return web.FileResponse(root / "static" / name)

    async def state(request):
        controller.client_seen = time.monotonic()
        return web.json_response({**controller.snapshot(), "providers": settings.public(),
                                  "agent_motion": agent_motion, "studio_agent_mode": studio.agent_mode,
                                  "studio_autonomy_level": studio.autonomy_level,
                                  "auto_permit": motion.auto_permit,
                                  "lan_open": token is None})

    async def configure(request):
        values = await request.json()
        async with operation_lock:
            await stop_live("operator_settings")
            await motion.stop(disarm=True)
            await controller.stop()
            return web.json_response(settings.save(values))

    async def command_inner(request):
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError("请求须为对象")
        action = body.get("action")
        preset=body.get('motion_preset') or None
        if preset is not None:
            if not isinstance(preset,str) or action not in {'input','reply','manual','switch'}:
                raise ValueError('该操作不支持动作联动')
            motion.preflight_preset(body.get('body') if action=='switch' else controller.body,preset)
            if action=='input' and controller.mode!='model_auto':
                raise ValueError('请恢复模型模式，或在人工回复区显式联动')
            if action=='switch' and not body.get('continue'):
                raise ValueError('切换联动需要选择继续对话')
        result = {}
        if action == "output":
            await controller.set_output(body.get("mode"), body.get("body"))
        elif action == "connect":
            await controller.connect_body(body.get("body"), body.get("settings", {}))
        elif action == "disconnect":
            await controller.disconnect_body(body.get("body"))
        elif action == "volume":
            result["volume"] = await controller.device_volume(body.get("body"), body.get("level"))
        elif action == "audible":
            controller.confirm_audible(body.get("request_id"))
        elif action == "new":
            await controller.new_session(body.get("group", "TEST"))
        elif action == "input":
            result["request_id"] = await controller.submit(body.get("text"))
        elif action == "reply":
            result["request_id"] = await controller.reply()
        elif action == "switch":
            await controller.switch(body.get("body"), bool(body.get("continue", False)))
        elif action == "stop":
            await controller.stop()
        elif action == 'voice_stop':
            await controller.stop()
        elif action == "pause":
            await controller.stop(pause=True)
        elif action == "takeover":
            await controller.takeover()
        elif action == "resume":
            await controller.resume()
        elif action == "manual":
            result["request_id"] = await controller.manual_reply(body.get("text"))
        elif action == "edit":
            await controller.edit(body.get("turn_id"), body.get("text"))
        elif action == "playback":
            if body.get("phase") not in {"started", "completed", "interrupted"}:
                raise ValueError("播放状态无效")
            result["accepted"] = controller.playback(body.get("request_id"), body["phase"])
        else:
            raise ValueError("未知操作")
        if preset:
            request_id=result.get('request_id') or controller.request_id
            if not request_id:
                raise ValueError('没有实际回复请求，不触发动作')
            await motion.follow_reply(request_id,preset)
        return web.json_response({"ok": True, **result})

    async def command(request):
        nonlocal live_transition
        async with operation_lock:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("请求须为对象")
            action=body.get('action')
            if action == "stop" and body.get("page_unload") is True and (live.active or transitioning()):
                return web.json_response({"ok": True})
            live_switch = action == "switch" and (live.active or transitioning())
            target = body.get("body")
            preset = body.get("motion_preset") or None
            if live_switch and live.motion_context_only:
                preset = None
            if preset is not None and action in ("input", "reply", "manual", "switch"):
                motion.require_control("operator")
            if live_switch:
                if transitioning():
                    raise ValueError("实时通话正在接通或切换，请稍候")
                if target not in ("reachy", "go2"):
                    raise ValueError("请选择 Reachy 或 Go2")
                # Only the destination body's own preset travels with the handoff; it is
                # checked here (link, permission, SDK mapping) before anything moves.
                if preset is not None:
                    if not isinstance(preset, str):
                        raise ValueError("联动动作无效")
                    motion.preflight_preset(target, preset)
            if action in LIVE_ENDS:
                await stop_live("operator_" + action)
            elif live.active and not transitioning() and action == "voice_stop":
                await live.cut()
            voice_only=(action in {'input','reply','manual'} and not preset
                        and motion.allows_independent_voice())
            if action not in {"playback", "audible", 'voice_stop'} and not voice_only:
                try:
                    await motion.stop(disarm=action in {"new", "connect", "disconnect", "output"}
                                      or (action=='switch' and not preset))
                except ValueError:
                    if body.get("action") in {"stop", "pause"}:
                        await controller.stop(pause=body.get("action") == "pause")
                    raise
            if live_switch:
                try:
                    if live.active:
                        await live.suspend_for_switch()
                        await live.set_options({"motion_preset": preset})
                    await controller.switch(target, False)
                except (Exception, asyncio.CancelledError):
                    await stop_live("body_switch_failed")
                    raise
                if live.active:
                    live_transition = asyncio.create_task(live.switch_body(target, bool(body.get("continue", False))))
                return web.json_response({"ok": True})
            return await command_inner(request)

    async def motion_state(request):
        motion.last_seen = time.monotonic()
        return web.json_response(motion.snapshot())

    async def console_state(request):
        """Both bodies at a glance, with every gesture's current permission and reason."""
        motion.last_seen = time.monotonic()
        return web.json_response(await console.capabilities())

    async def console_command(request):
        """say / move / say+move for the operator's console and, later, an agent."""
        async with operation_lock:
            data = await request.json()
            if transitioning():
                raise ValueError("实时通话正在接通或切换，请稍候")
            return web.json_response(await console.act(data, stop_live))

    async def studio_state(request):
        """Studio catalog, team, saved designs (every version) and the robot run in progress."""
        motion.last_seen = time.monotonic()
        snapshot = studio.snapshot()
        if request.query.get("part") == "status":
            snapshot.pop("library")
            snapshot.pop("catalog")
        return web.json_response(snapshot)

    async def studio_command(request):
        data = await request.json()
        if not isinstance(data, dict):
            raise ValueError("请求须为对象")
        action = data.get("action")
        actor = data.get("actor", "participant")
        if actor not in ("participant", "researcher"):
            raise ValueError("操作者身份无效")
        if action in ("ai_describe", "ai_ask"):  # slow model calls; they touch no robot state
            result = await (studio.ai_describe if action == "ai_describe" else studio.ai_ask)(data, actor)
            return web.json_response({"ok": True, **result})
        async with operation_lock:
            if action == "team":
                result = {"team": studio.store.set_team(data.get("team"))}
                with contextlib.suppress(RuntimeError):
                    if controller.logfile:
                        controller.emit("studio_team", group=result["team"]["group"],
                                        members=len(result["team"]["members"]))
            elif action == "save":
                design_id = data.get("design_id") or None
                if design_id is not None and not isinstance(design_id, str):
                    raise ValueError("方案编号无效")
                result = {"design": studio.store.save(data.get("design"), design_id=design_id,
                                                      note=data.get("note", ""), saved_by=actor,
                                                      change_kind=data.get("change_kind", "design"))}
            elif action == "archive":
                studio.store.archive(data.get("design_id"))
                result = {}
            elif action == "keep_pose":
                result = {"pose": studio.store.keep_pose(data.get("body"), data.get("pose"))}
            elif action == "drop_pose":
                studio.store.drop_pose(data.get("pose_id"))
                result = {}
            elif action == "rehearsal":
                result = {"rehearsal": studio.set_rehearsal(data)}
                try:  # a live call picks the rehearsal context up now; otherwise at its next (re)start
                    await live.refresh_instructions()
                except (RuntimeError, OSError):
                    result["live_refresh"] = "failed"
            elif action == "agent_mode":
                studio.set_agent_mode(
                    data.get("enabled"),
                    level=data.get("level"),
                    proactive_seconds=data.get("proactive_seconds"),
                    actor=actor,
                )
                result = {"agent": studio.snapshot()["agent"]}
                try:
                    await live.refresh_studio_tool()
                except (RuntimeError, OSError):
                    result["live_refresh"] = "failed"
            elif action == "agent_design":
                design_id = data.get("design_id")
                if not isinstance(design_id, str) or not design_id:
                    raise ValueError("请选择一个作品库方案")
                enabled = studio.store.set_agent_enabled(design_id, data.get("enabled"))
                result = {"design_id": design_id, "enabled": enabled, "agent": studio.snapshot()["agent"]}
                try:
                    await live.refresh_studio_tool()
                except (RuntimeError, OSError):
                    result["live_refresh"] = "failed"
            elif action == "preview":
                result = studio.screen_event({**data, "actor": actor})
            elif action == "ai_toggle":
                result = {"ai": {"enabled": studio.set_ai(data.get("enabled"), actor)}}
            elif action == "take":
                result = studio.log_take(data, actor)
            elif action == "take_use":
                result = studio.use_take(data, actor)
            elif action == "run":
                if transitioning():
                    raise ValueError("实时通话正在接通或切换，请稍候")
                if data.get("permit") is True or motion.auto_permit:
                    # The research team confirmed the scene for this run (or enabled auto-permit):
                    # same switches the 动作控制 page offers, applied together so the run cannot surprise anyone.
                    if motion.control != "woz":
                        if motion.task and not motion.task.done():
                            raise ValueError("请先等待或停止当前动作，再开始实机演绎")
                        live.action_agent.revoke()
                        motion.control = "woz"
                        with contextlib.suppress(RuntimeError):
                            controller.emit("motion_control", control="woz", reason="studio_run")
                    if data.get("body") == "reachy":
                        motion.armed = True
                result = await studio.start_robot(data, actor=actor)
            elif action == "stop":
                await motion.stop()
                result = {}
            else:
                raise ValueError("未知的编排操作")
            return web.json_response({"ok": True, **result})

    async def studio_sound(request):
        path = studio.sound_path(request.match_info["sound"])
        return web.FileResponse(path, headers={"Content-Type": "audio/wav"})

    async def studio_export(request):
        kind = request.query.get("format")
        stamp = time.strftime("%Y%m%d-%H%M")
        if kind == "json":
            return web.Response(body=studio.store.export_json().encode("utf-8"), content_type="application/json",
                                headers={"Content-Disposition": f'attachment; filename="studio-{stamp}.json"'})
        if kind == "csv":
            return web.Response(body=studio.store.export_csv().encode("utf-8"), content_type="text/csv",
                                headers={"Content-Disposition": f'attachment; filename="studio-{stamp}.csv"'})
        raise ValueError("导出格式须为 json 或 csv")

    async def motion_command(request):
        async with operation_lock:
            data = await request.json()
            if not isinstance(data, dict):
                raise ValueError("动作请求格式无效")
            action = data.get("action")
            if action == "mini_featured":
                preset = data.get("preset")
                if not isinstance(preset, str):
                    raise ValueError("请选择一个 Mini 动作")
                await motion.set_mini_featured(data.get("enabled"), preset=preset)
            elif action == "mini_featured_all":
                await motion.set_mini_featured(data.get("enabled"))
            elif action == "go2_featured":
                preset = data.get("preset")
                if not isinstance(preset, str):
                    raise ValueError("请选择一个 Go2 动作")
                await motion.set_go2_featured(data.get("enabled"), preset=preset)
            elif action == "go2_featured_all":
                await motion.set_go2_featured(data.get("enabled"))
            elif action == "set_featured":
                await motion.set_featured(data.get("body"), data.get("presets"))
            elif action == "go2_move_allowed":
                enabled = data.get("enabled")
                if type(enabled) is not bool:
                    raise ValueError("请明确选择是否允许 Go2 微步位移")
                motion.go2_move_allowed = enabled
                with contextlib.suppress(RuntimeError):
                    controller.emit("go2_move_allowed", enabled=enabled)
            elif action == "call_permission":
                body, enabled = data.get("body"), data.get("enabled")
                if body not in ("reachy", "go2") or type(enabled) is not bool:
                    raise ValueError("请选择身体并明确通话动作许可")
                if enabled:
                    if not agent_motion:
                        raise ValueError("工作坊模式：Agent 自主选择动作已冻结，动作由现场人工触发")
                    if motion.control != "agent":
                        raise ValueError("请先把动作交给 Agent 控制")
                    controller._allowed()
                    configured = settings.public()
                    native_mini = body == "reachy" and supports_mini_gesture_tool(configured["realtime_model"])
                    if not native_mini and not configured["deepseek_configured"]:
                        raise ValueError("请先在模型页配置 DeepSeek 动作决策密钥")
                    live.action_agent.grants.add(body)
                else:
                    live.action_agent.revoke(body)
                if controller.logfile:
                    controller.emit('call_gesture_permission', body=body, enabled=enabled)
            elif action == "arm":
                if type(data.get("enabled")) is not bool:
                    raise ValueError("请明确选择动作许可")
                if not data["enabled"]:
                    await motion.stop(disarm=True)
                else:
                    motion.armed = True
            elif action == "auto_permit":
                enabled = data.get("enabled")
                if type(enabled) is not bool:
                    raise ValueError("请明确选择是否开启自动授权")
                motion.auto_permit = enabled
                if enabled:
                    if motion.control == "woz":
                        motion.armed = True
                else:
                    motion.armed = False
                    motion.go2_armed = False
                with contextlib.suppress(RuntimeError):
                    controller.emit("motion_auto_permit", enabled=enabled)
            elif action == "control":
                mode = data.get("mode")
                if mode not in ("agent", "woz"):
                    raise ValueError("动作控制只能是 agent 或 woz")
                if mode == "agent" and not agent_motion:
                    raise ValueError("工作坊模式：Agent 自主选择动作已冻结，动作由现场人工触发")
                if mode != motion.control:
                    if motion.task and not motion.task.done():
                        raise ValueError("请先停止或完成当前动作或编排，再切换控制方")
                    live.action_agent.revoke()
                    motion.control = mode
                    with contextlib.suppress(RuntimeError):
                        controller.emit("motion_control", control=mode)
            elif action == "play":
                await motion.start([{"type": "move", "preset": data.get("preset")}],independent=True)
            elif action == "go2_arm":
                if type(data.get('enabled')) is not bool:
                    raise ValueError('请明确选择 Go2 动作许可')
                if data['enabled']:
                    motion.arm_go2(data.get('preset', 'stretch'))
                else:
                    try:
                        await motion.stop()
                    finally:
                        motion.go2_armed=False
            elif action == "go2_play":
                await motion.start([{'type':'go2_move','preset':data.get('preset')}],independent=True)
            elif action == "go2_confirm":
                if data.get('observed') is not True:
                    raise ValueError('需要现场确认动作完整且已站稳')
                await motion.confirm_go2()
            elif action == 'go2_clear_unobserved':
                if data.get('not_observed') is not True:
                    raise ValueError('需明确标记上次动作未被观察')
                await motion.clear_go2_unobserved()
            elif action == "run":
                if live.active or transitioning():
                    raise ValueError("实时通话中不能运行编排片段，请先挂断")
                await motion.start(data.get("steps"))
            elif action == "save":
                await motion.save(data.get("name"), data.get("steps"))
            elif action == "stop":
                live.action_agent.revoke()
                await motion.stop()
            elif action == "reconcile":
                await motion.reconcile()
            elif action == 'go2_readiness':
                return web.json_response({'standing':await motion._go2_standing(),
                    'catalog':motion.snapshot()['go2_presets'],'sources':SOURCES,'motor_commands_sent':0})
            else:
                raise ValueError("未知动作操作")
            return web.json_response(motion.snapshot())

    async def audio_input(request):
        async with operation_lock:
            if live.active or transitioning():
                raise ValueError("实时通话中不能按键录音，请先挂断")
            preset=request.headers.get('X-Motion-Preset') or None
            if preset:
                motion.require_control("operator")
            if preset or motion.kind not in ('independent', 'studio'):
                await motion.stop()
            if preset:
                motion.preflight_preset(controller.body,preset)
            data = await request.read()
            try:
                epoch = int(request.headers["X-Body-Epoch"])
            except (KeyError, ValueError):
                raise ValueError("录音请求缺少有效的身体版本")
            request_id=await controller.submit_audio(data,epoch)
            if preset:
                await motion.follow_reply(request_id,preset)
            return web.json_response({'request_id':request_id},status=202)

    async def audio_output(request):
        audio = controller.audio
        if not audio or audio["request_id"] != request.match_info["request"]:
            raise web.HTTPNotFound()
        return web.FileResponse(audio["path"], headers={"Content-Type": "audio/wav"})

    async def audio_outputs(request):
        names = await asyncio.to_thread(controller.bodies.outputs) if hasattr(controller.bodies, "outputs") else []
        return web.json_response({"outputs": names})

    async def release_live_socket():
        nonlocal live_owner
        async with operation_lock:
            try:
                await stop_live("page_closed")
            finally:
                live.notify = None
                live_owner = None

    async def live_socket(request):
        """Browser mic and call controls for the realtime mode. The first message is a hello."""
        nonlocal live_owner, live_release, live_transition
        ws = web.WebSocketResponse(timeout=2, heartbeat=20, max_msg_size=256 * 1024)
        await ws.prepare(request)
        try:
            hello = await ws.receive(timeout=5)
            data = json.loads(hello.data) if hello.type == web.WSMsgType.TEXT else {}
        except (asyncio.TimeoutError, json.JSONDecodeError, TypeError):
            data = {}
        supplied = data.get("token") if isinstance(data, dict) else None
        if token is not None and (
                not isinstance(supplied, str) or not supplied.isascii() or not secrets.compare_digest(supplied, token)):
            await ws.close(code=4403, message=b"forbidden")
            return ws
        if token is None and (not isinstance(data, dict) or data.get("type") != "hello"):
            await ws.close(code=1008, message=b"expected hello")
            return ws
        if live_owner is not None:
            await ws.send_json({"type": "error", "message": "已有另一个页面在使用实时通话"})
            await ws.close()
            return ws

        async def send(message):
            if not ws.closed:
                await ws.send_json(message)

        async def start(options):
            try:
                options = {**options, "motion_context_only": True}
                await live.start(options)
            except ValueError as exc:
                await send({"type": "error", "message": str(exc)})
            except (RuntimeError, OSError):
                await live.end("start_failed")
                await send({"type": "error", "message": "实时通话启动失败，请检查本机配置与运行日志"})

        live_owner, live.notify = ws, send
        try:
            await send({"type": "status", **live.snapshot()})
            async for message in ws:
                if message.type == web.WSMsgType.BINARY:
                    await live.feed_mic(message.data)
                    continue
                if message.type != web.WSMsgType.TEXT:
                    continue
                try:
                    data = json.loads(message.data)
                    kind = data.get("type") if isinstance(data, dict) else None
                    if kind == "start":
                        async with operation_lock:
                            if live.active or transitioning():
                                raise ValueError("已经在通话中")
                            live_transition = asyncio.create_task(start(data))
                    elif kind == "options" and not transitioning():
                        await live.set_options(data)
                    elif kind == "cut" and not transitioning():
                        await live.cut()
                    elif kind == "stop":
                        async with operation_lock:
                            await stop_live("operator")
                except json.JSONDecodeError:
                    pass
                except ValueError as exc:
                    await send({"type": "error", "message": str(exc)})
        finally:
            # aiohttp may cancel a request when its browser disconnects.
            # The owner is released only after the output and cloud client stop.
            live_release = asyncio.create_task(release_live_socket())
            await asyncio.shield(live_release)
        return ws

    async def export(request):
        out = io.StringIO()
        fields = ["seq", "utc", "monotonic_s", "event", "session_id", "group", "body",
                  "mode", "epoch", "request_id", "context_revision", "source", "details"]
        writer = csv.DictWriter(out, fieldnames=fields)
        writer.writeheader()
        for event in controller.events:
            row = {key: event.get(key, "") for key in fields[:-1]}
            row["details"] = json.dumps({k: v for k, v in event.items() if k not in fields}, ensure_ascii=False)
            writer.writerow({k: "'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) else v
                             for k, v in row.items()})
        return web.Response(body=("\ufeff" + out.getvalue()).encode("utf-8"), content_type="text/csv",
                            headers={"Content-Disposition": 'attachment; filename="workshop-events.csv"'})

    async def watchdog():
        while True:
            await asyncio.sleep(1)
            try:
                await controller.check_client_lease()
                if motion.task and not motion.task.done() and time.monotonic() - motion.last_seen > 12:
                    await motion.stop(disarm=True)
                    await controller.stop(pause=True)
            except ValueError:
                pass  # Stop failure is already visible as a fault; never resume.

    async def shutdown(application):
        async with operation_lock:
            await stop_live("server_shutdown")
        ws = live_owner
        if ws is not None:
            await ws.close(code=1001)

    async def lifecycle(application):
        task = asyncio.create_task(watchdog())
        try:
            yield
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            if live_release is not None:
                await asyncio.gather(live_release, return_exceptions=True)
            try:
                # An unconfirmed Go2 gesture makes stop() raise to warn the operator; at
                # shutdown that warning has no one to read it, so close the outputs anyway.
                with contextlib.suppress(ValueError):
                    await motion.stop(disarm=True)
            finally:
                await controller.close()

    app.on_shutdown.append(shutdown)
    app.cleanup_ctx.append(lifecycle)
    app.add_routes([web.get("/", panel), web.get("/classic", retired), web.get("/panel", retired),
                    web.get("/static/{name}", assets),
                    web.get("/api/workshop/state", state),
                    web.get("/api/workshop/motion", motion_state),
                    web.post("/api/workshop/motion", motion_command),
                    web.get("/api/workshop/console", console_state),
                    web.post("/api/workshop/console", console_command),
                    web.get("/api/workshop/studio", studio_state),
                    web.post("/api/workshop/studio", studio_command),
                    web.get("/api/workshop/studio/sound/{sound}", studio_sound),
                    web.get("/api/workshop/studio/export", studio_export),
                    web.post("/api/workshop/settings", configure),
                    web.post("/api/workshop/command", command),
                    web.post("/api/workshop/audio", audio_input),
                    web.get("/api/workshop/audio/{request}", audio_output),
                    web.get("/api/workshop/outputs", audio_outputs),
                    web.get("/live", live_socket),
                    web.get("/api/workshop/export", export)])
    return app
