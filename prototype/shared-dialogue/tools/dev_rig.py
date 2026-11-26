#!/usr/bin/env python3
"""Hardware-free rehearsal rig for the one-console workbench (全盘控制).

Runs the real workbench — controller, shared memory, body router, motion runner, console
API and the panel page — in "机器人机身" mode against stand-ins:

  Mini  a virtual USB speaker that "plays" each line in real time (silently) and a fake
        Reachy control service that accepts the same gesture requests as the real one
  Go2   a virtual speaker and a fake WebRTC data channel that acknowledges gestures and
        reports simulated movement and settling
  Talk  canned replies and short tone "speech" instead of DeepSeek / Qwen / 晓晓

Nothing here contacts a robot, the internet or a paid service, and nothing is written to
the personal data folder: a temporary folder is used and removed at exit.

    cd prototype/shared-dialogue
    <venv>/bin/python tools/dev_rig.py            # opens http://127.0.0.1:8767/#<token>

Use it to learn the console before going to the robots, or to check a change. The
terminal prints every line and gesture the bodies would have performed.
"""
import argparse
import asyncio
import hashlib
import json
import math
from pathlib import Path
import secrets
import shutil
import struct
import sys
import tempfile
import threading
import time
import uuid
import wave
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aiohttp import web  # noqa: E402

from woz.audio import decode_audio  # noqa: E402
from woz.body_router import BodyRouter  # noqa: E402
from woz.go2_link import Go2SpeakerWithLink  # noqa: E402
from woz.motion_runner import PRESETS  # noqa: E402
from woz.providers import ProviderSettings  # noqa: E402
from woz.stream_source import StreamablePCM  # noqa: E402
from woz.workshop import WorkshopController  # noqa: E402
from woz.workshop_server import create_workshop_app  # noqa: E402

NAMES = {"reachy": "Mini", "go2": "Go2"}


def say(tag, message):
    print(time.strftime("%H:%M:%S"), "[" + tag + "]", message, flush=True)


# ---------------------------------------------------------------- dialogue stand-ins
class RigProviders:
    """Canned replies in place of DeepSeek and Qwen ASR. Same call shapes, no network."""

    def __init__(self, settings):
        self.settings = settings

    async def generate(self, messages):
        await asyncio.sleep(0.6)
        body = "Go2" if "当前身体：Go2" in messages[0]["content"] else "Mini"
        heard = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
        heard = heard.split("（")[0][:24]
        return {"text": "（排练回复 · " + body + "）你说的是“" + heard + "”，我们接着聊。",
                "model": "rig-canned", "provider_request_id": "rig"}

    async def transcribe(self, audio):
        await asyncio.sleep(0.3)
        return {"text": "（排练）这是一段录音。", "model": "rig", "provider_request_id": "rig"}


class RigSpeech:
    """Short beeps whose length follows the text, cached like the real voices."""

    def __init__(self, root):
        self.root = Path(root)
        self.last_receipt = {}

    def profile(self):
        return {"id": "rig-tone", "label": "排练提示音（不是真实声线）", "engine": "rig"}

    async def synthesize(self, text):
        self.root.mkdir(parents=True, exist_ok=True)
        target = self.root / (hashlib.sha256(text.encode()).hexdigest()[:24] + ".wav")
        if not target.exists():
            rate, frames = 24000, bytearray()
            seconds = min(12.0, 0.6 + 0.16 * len(text))
            for i in range(int(rate * seconds)):
                t = i / rate
                syllable = (t * 5) % 1  # five soft "syllables" per second
                envelope = math.sin(math.pi * syllable) ** 2 if syllable < 0.8 else 0.0
                tone = 440 + 120 * math.sin(2 * math.pi * 0.7 * t)
                frames += struct.pack("<h", int(5000 * envelope * math.sin(2 * math.pi * tone * t)))
            with wave.open(str(target), "wb") as out:
                out.setparams((1, 2, rate, 0, "NONE", "not compressed"))
                out.writeframes(bytes(frames))
        self.last_receipt = {"engine": "rig", "voice": "rig-tone"}
        return target

    async def close(self):
        pass


# -------------------------------------------------------------------- body stand-ins
class VirtualSpeaker:
    """A body speaker that consumes audio in real time without making sound."""

    transport = None

    def __init__(self, emit, name="Mini"):
        self.emit, self.name = emit, name
        self.source = StreamablePCM(self._source_event)
        self.guard = threading.Lock()
        self.connected, self.request, self.clock = False, None, None
        self.volume = 50
        self.output_device = {"index": -1, "name": self.name + " 虚拟扬声器", "hostapi": "rig", "channels": 1}

    def _source_event(self, event, **fields):
        mapped = {"speech_source_started": "device_audio_started",
                  "speech_source_completed": "device_audio_source_completed"}
        if event in mapped and fields.get("request_id") == self.request:
            say(self.name, "开始出声" if event == "speech_source_started" else "这句播完")
            self.emit(mapped[event], completion_basis="rig_clock", **fields)

    async def _tick(self):
        next_at = time.monotonic()
        while self.connected:
            with self.guard:
                self.source.render()
            next_at += 0.02
            await asyncio.sleep(max(0.0, next_at - time.monotonic()))

    async def connect(self, settings):
        self.connected = True
        self.clock = asyncio.create_task(self._tick())
        say(self.name, "虚拟扬声器已连接")
        self.emit("device_output_selected", output_device=self.output_device, audio_path="rig")

    def ready(self):
        return self.connected

    async def play(self, path, request):
        clip = await asyncio.to_thread(decode_audio, path)
        with self.guard:
            self.request = request
            self.source.play(clip, request)
        self.emit("device_audio_accepted", request_id=request, completion_basis="rig_queued",
                  hardware_audibility="not_measured", duration_s=round(clip.duration, 3))

    async def stop(self):
        with self.guard:
            if self.source.busy:
                say(self.name, "停止出声")
            self.source.stop("operator")
            self.request = None
        return {"completion_basis": "rig_flushed", "device_feedback": False}

    async def volume_control(self, level=None):
        if level is not None:
            self.volume = level
        return self.volume

    async def close(self):
        self.connected = False
        if self.clock:
            self.clock.cancel()
            await asyncio.gather(self.clock, return_exceptions=True)


class RigPubSub:
    """The parts of the Go2 data channel the workbench uses: sport requests and sport state."""

    def __init__(self):
        self.subscriptions = {}
        self.sport_timer = None
        self.motion_until = 0.0

    def subscribe(self, topic, callback):
        self.subscriptions[topic] = callback
        if topic == "rt/lf/sportmodestate":
            loop = asyncio.get_running_loop()

            def sport_state():
                height = 0.26 if loop.time() < self.motion_until else 0.32
                self.subscriptions[topic]({"data": {
                    "body_height": height, "velocity": [0.0, 0.0, 0.0], "yaw_speed": 0.0}})
                self.sport_timer = loop.call_later(0.05, sport_state)

            if self.sport_timer:
                self.sport_timer.cancel()
            self.sport_timer = loop.call_later(0.05, sport_state)

    def unsubscribe(self, topic):
        self.subscriptions.pop(topic, None)
        if topic == "rt/lf/sportmodestate" and self.sport_timer:
            self.sport_timer.cancel()
            self.sport_timer = None

    async def publish_request_new(self, topic, payload):
        say("Go2", "收到动作请求 " + json.dumps(payload, ensure_ascii=False) + "（排练：不会真的动）")
        self.motion_until = asyncio.get_running_loop().time() + 0.4
        await asyncio.sleep(0.4)
        return {"data": {"header": {"status": {"code": 0}}}}


class RigGo2(VirtualSpeaker):
    def __init__(self, emit):
        super().__init__(emit, "Go2")
        self.volume = 7  # Go2 volume runs 0–10
        self.transport = type("RigTransport", (), {})()
        self.transport.connected = False
        self.transport.conn = type("RigConn", (), {})()
        self.transport.conn.datachannel = type("RigChannel", (), {})()
        self.transport.conn.datachannel.pub_sub = RigPubSub()

    async def connect(self, settings):
        await super().connect(settings)
        self.transport.connected = True
        say("Go2", "虚拟动作链路已连接（" + str(settings.get("network")) + " " + str(settings.get("ip")) + "）")

    async def close(self):
        self.transport.connected = False
        await super().close()


def rig_link(emit):
    return RigGo2(emit)


# ------------------------------------------------------------ Reachy service stand-in
def reachy_service():
    """Routes the workbench calls on the Reachy control service, with the same timing."""
    moves = {}

    def running():
        now = time.monotonic()
        for key in [k for k, end in moves.items() if end <= now]:
            moves.pop(key)
        return [{"uuid": key} for key in moves]

    async def status(request):
        return web.json_response({"state": "running", "simulation_enabled": False, "mockup_sim_enabled": False,
                                  "backend_status": {"error": None}, "error": None, "version": "rig"})

    async def media(request):
        return web.json_response({"available": True, "released": False, "no_media": False})

    async def ok(request):
        return web.json_response({"status": "ok"})

    volume = {"value": 50}

    async def volume_current(request):
        return web.json_response({"volume": volume["value"], "platform": "rig", "device": "rig"})

    async def volume_set(request):
        volume["value"] = int((await request.json())["volume"])
        return web.json_response({"volume": volume["value"], "platform": "rig", "device": "rig"})

    async def move_running(request):
        return web.json_response(running())

    async def play(request):
        name = request.match_info["move"]
        seconds = PRESETS.get(name, ("", "", 2.0))[2]
        key = str(uuid.uuid4())
        moves[key] = time.monotonic() + seconds
        say("Mini", "动作 " + name + " 开始（约 " + str(seconds) + " 秒；排练：不会真的动）")
        return web.json_response({"uuid": key})

    async def goto(request):
        body = await request.json()
        seconds = float(body.get("duration", 0.5))
        key = str(uuid.uuid4())
        moves[key] = time.monotonic() + seconds
        head = body.get("head_pose") or {}
        say("Mini", "姿态 goto %.1f 秒：俯仰 %.2f、转向 %.2f、侧倾 %.2f、身体 %.2f、触角 %s（弧度；排练：不会真的动）" % (
            seconds, head.get("pitch", 0), head.get("yaw", 0), head.get("roll", 0), body.get("body_yaw") or 0,
            body.get("antennas")))
        return web.json_response({"uuid": key})

    async def antennas(request):
        return web.json_response([0.0, 0.0])

    async def stop(request):
        key = (await request.json()).get("uuid")
        if moves.pop(key, None) is None:
            return web.json_response({"detail": "not found"}, status=404)
        say("Mini", "动作已停止")
        return web.json_response({"message": "stopped"})

    app = web.Application()
    app.add_routes([web.get("/api/daemon/status", status), web.get("/api/media/status", media),
                    web.post("/api/media/play_sound", ok), web.post("/api/media/stop_sound", ok),
                    web.get("/api/volume/current", volume_current), web.post("/api/volume/set", volume_set),
                    web.get("/api/move/running", move_running),
                    web.post("/api/move/play/recorded-move-dataset/{dataset:.+}/{move}", play),
                    web.post("/api/move/goto", goto),
                    web.get("/api/state/present_antenna_joint_positions", antennas),
                    web.post("/api/move/stop", stop)])
    return app


async def main(args):
    data = Path(tempfile.mkdtemp(prefix="workbench-rig-"))
    runtime = data / "workshop"
    runtime.mkdir(parents=True)
    service = web.AppRunner(reachy_service(), access_log=None, shutdown_timeout=1)
    await service.setup()
    site = web.TCPSite(service, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    (runtime / "devices.private.json").write_text(json.dumps({
        "reachy": {"url": "http://127.0.0.1:%d" % port, "audio_path": "usb"},
        "go2": {"audio_path": "webrtc", "speaker": "", "network": "wired", "ip": "192.168.123.161",
                "key_file": "", "motion_link": False}}), encoding="utf-8")

    router = BodyRouter(runtime, {"reachy": VirtualSpeaker, "go2": RigGo2})
    router.speaker_factory = lambda emit: VirtualSpeaker(emit, "Go2 音箱")
    router.linked_speaker_factory = lambda emit: Go2SpeakerWithLink(
        emit, speaker_factory=lambda e: VirtualSpeaker(e, "Go2 音箱"), link_factory=rig_link)
    settings = ProviderSettings(runtime / "providers.private.json")
    # Placeholder keys unlock the buttons; the realtime address points at a closed local
    # port, so even the realtime call button can never reach a cloud service from the rig.
    settings.save({"deepseek_key": "rig-not-a-key", "qwen_key": "rig-not-a-key",
                   "realtime_url": "ws://127.0.0.1:9/api-ws/v1/realtime"})
    controller = WorkshopController(runtime, RigProviders(settings), RigSpeech(runtime / "cache"), router)
    token = secrets.token_urlsafe(24)
    app = create_workshop_app(ROOT, token, data, controller, settings)
    runner = web.AppRunner(app, access_log=None, shutdown_timeout=1)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", args.port).start()
    url = "http://127.0.0.1:%d/#%s" % (args.port, token)
    say("rig", "排练台已启动：" + url)
    say("rig", "这里没有真实机器人、网络或付费服务；实时通话在排练台不可用，请用打字或“全盘控制”。")
    say("rig", "按 Ctrl+C 退出，临时数据会删除。")
    say("rig", "建议顺序：设置与记录页连接 Mini 和 Go2 → 输出方式选“机器人机身”→ 建立场次 → 编排设计 / 动作控制。")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()
        await service.cleanup()
        shutil.rmtree(data, ignore_errors=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="全盘控制排练台：不连机器人、不联网、不花钱")
    parser.add_argument("--port", type=int, default=8767)
    parser.add_argument("--no-browser", action="store_true")
    try:
        asyncio.run(main(parser.parse_args()))
    except KeyboardInterrupt:
        pass
