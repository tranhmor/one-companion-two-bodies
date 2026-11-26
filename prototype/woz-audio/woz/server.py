import asyncio
import contextlib
import csv
import io
import json
import secrets
import uuid

from aiohttp import web

from .audio import decode_audio
from .controller import Controller
from .speech import Synthesizer

CONTROLLER = web.AppKey("controller", Controller)
TOKEN = web.AppKey("token", str)
TASKS = web.AppKey("tasks", list)


def create_app(root, token=None, data_dir=None):
    controller = Controller(root, data_dir=data_dir)

    @web.middleware
    async def guard(request, handler):
        host = request.host.split(":")[0]
        if host not in {"127.0.0.1", "localhost"}:
            raise web.HTTPForbidden(text="Local access only")
        origin = request.headers.get("Origin")
        if origin and origin != f"http://{request.host}":
            raise web.HTTPForbidden(text="Origin rejected")
        if request.path.startswith("/api/") and not secrets.compare_digest(
                request.headers.get("X-WOZ-Token", ""), request.app[TOKEN]):
            raise web.HTTPForbidden(text="请使用启动窗口给出的完整地址")
        try:
            result = await handler(request)
        except (ValueError, FileNotFoundError) as exc:
            return web.json_response({"error": str(exc) if isinstance(exc, ValueError)
                                      else "音频文件不存在"}, status=400)
        except (RuntimeError, OSError) as exc:
            controller.emit("operation_failed", error_type=type(exc).__name__)
            return web.json_response({"error": "操作失败，请查看事件记录和安装说明",
                                       "error_type": type(exc).__name__}, status=400)
        result.headers["Cache-Control"] = "no-store"
        result.headers["X-Content-Type-Options"] = "nosniff"
        result.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self'; script-src 'self'; "
            "connect-src 'self'; img-src 'self'; media-src 'self' blob:; object-src 'none'; frame-ancestors 'none'")
        return result

    app = web.Application(middlewares=[guard], client_max_size=33 * 1024 * 1024)
    app[CONTROLLER], app[TOKEN], app[TASKS] = controller, token or secrets.token_urlsafe(32), []

    async def index(request):
        return web.FileResponse(root / "static/index.html")

    async def static(request):
        name = request.match_info["name"]
        if name not in {"app.js", "style.css"}:
            raise web.HTTPNotFound()
        return web.FileResponse(root / "static" / name)

    async def state(request):
        return web.json_response(controller.state())

    async def config(request):
        return web.json_response(controller.config)

    async def voices(request):
        return web.json_response(await controller.synth.voices())

    async def voice_preview(request):
        if controller.session:
            raise ValueError("请在开始场次前试听声音")
        payload = await request.json()
        if not isinstance(payload, dict):
            raise ValueError("请求须为对象")
        voice, rate = payload.get("voice"), payload.get("rate", 0)
        if not isinstance(voice, str) or not voice or len(voice) > 150 or type(rate) is not int or not -5 <= rate <= 5:
            raise ValueError("请选择有效声线和语速")
        synth = Synthesizer(controller.runtime / "cache", voice, rate,
                            natural_model_dir=controller.synth.natural_dir)
        try:
            path = await synth.synthesize("你好，我会在这里陪着你。你想说话的时候，我在听。")
            return web.Response(body=path.read_bytes(), content_type="audio/wav")
        finally:
            await synth.close()

    async def action(request):
        payload = await request.json()
        if not isinstance(payload, dict):
            raise ValueError("请求须为对象")
        name = payload.get("action")
        if name == "connect":
            await controller.configure(payload)
        elif name == "disconnect":
            await controller.disconnect()
        elif name == "volume_get":
            return web.json_response({"volume": await controller.volume_control()})
        elif name == "volume_set":
            if "volume" not in payload or payload["volume"] is None:
                raise ValueError("请提供 0–10 的机身音量")
            return web.json_response({"volume": await controller.volume_control(payload["volume"])})
        elif name == "start":
            controller.start_session(payload.get("participant"), payload.get("order", "ABC"))
        elif name == "end":
            await controller.end_session()
        elif name == "finish_condition":
            controller.finish_condition()
        elif name == "stage":
            controller.set_stage(payload.get("stage"))
        elif name == "speak":
            return web.json_response({"request_id": controller.speak(payload)})
        elif name == "stop":
            controller.stop()
        elif name == "pause":
            controller.set_paused(True)
        elif name == "resume":
            controller.set_paused(False)
        elif name == "prepare":
            await controller.prepare_presets(payload.get("voice"), payload.get("rate"))
        elif name == "memory_add":
            return web.json_response({"id": controller.memory_add(payload.get("text"), payload.get("approved"))})
        elif name == "memory_delete":
            controller.memory_delete(payload.get("id"))
        elif name == "marker":
            controller.marker(payload)
        elif name == "mic_start":
            device = payload.get("device")
            if device is not None and (not isinstance(device, int) or device < 0):
                raise ValueError("麦克风设备编号无效")
            await controller.mic_start(device)
        elif name == "mic_stop":
            if controller.mic:
                controller.stop("microphone_released")
        elif name == "mic_heartbeat":
            controller.heartbeat()
        else:
            raise ValueError("未知操作")
        return web.json_response({"ok": True})

    async def upload(request):
        data = await request.read()
        if not data or len(data) > 32 * 1024 * 1024:
            raise ValueError("请使用不超过 32 MB 的音频文件")
        folder = controller.runtime / "uploads"
        folder.mkdir(parents=True, exist_ok=True)
        key = uuid.uuid4().hex
        path = folder / (key + ".audio")
        path.write_bytes(data)
        try:
            clip = await asyncio.to_thread(decode_audio, path)
        except BaseException as exc:
            path.unlink(missing_ok=True)
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise ValueError("文件无法解码，须包含不超过 120 秒的音轨") from exc
        return web.json_response({"id": key, "duration_s": round(clip.duration, 2), "sha256": clip.sha256})

    async def export(request):
        logs = sorted((controller.runtime / "sessions").glob("*/events.jsonl"),
                      key=lambda p: p.stat().st_mtime)
        if not logs:
            raise ValueError("还没有场次记录")
        source = controller.logfile or logs[-1]
        records = [json.loads(line) for line in source.read_text(encoding="utf-8").splitlines()]
        fields = ["seq", "utc", "monotonic_s", "event", "session", "condition", "stage"]
        fields += sorted({key for row in records for key in row} - set(fields))
        out = io.StringIO()
        writer = csv.DictWriter(out, fieldnames=fields)
        writer.writeheader()
        for row in records:
            # Spreadsheet formula escaping for operator-entered notes.
            writer.writerow({k: ("'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) else v)
                             for k, v in row.items()})
        return web.Response(body=("\ufeff" + out.getvalue()).encode("utf-8"), content_type="text/csv",
                            headers={"Content-Disposition": 'attachment; filename="woz-events.csv"'})

    async def lifecycle(application):
        watchdog = asyncio.create_task(controller.watchdog())
        yield
        watchdog.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await watchdog
        await controller.close()

    app.cleanup_ctx.append(lifecycle)
    app.add_routes([web.get("/", index), web.get("/static/{name}", static),
        web.get("/api/state", state), web.get("/api/config", config), web.get("/api/voices", voices),
        web.post("/api/action", action), web.post("/api/upload", upload), web.get("/api/export", export),
        web.post("/api/voice-preview", voice_preview)])
    return app
