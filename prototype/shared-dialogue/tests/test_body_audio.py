"""Local protocol and cancellation tests; no real robots or model APIs."""
import asyncio
import contextlib
import tempfile
from pathlib import Path
import time
import unittest
import wave

from aiohttp import web
from aiohttp.test_utils import TestServer

from woz.body_audio import ReachyAudio, Go2Audio
from woz.body_router import BodyRouter
from woz.workshop import WorkshopController


def audio_file(folder):
    target=Path(folder)/"voice.wav"
    with wave.open(str(target),"wb") as stream:
        stream.setparams((1,2,48000,0,"NONE","not compressed"));stream.writeframes(b"\1\0"*4800)
    return target


class ReachyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=audio_file(self.tmp.name)
        self.calls=[];self.events=[];self.gate=None;self.entered=asyncio.Event()
        self.stop_status=200;self.volume=45;self.mismatch=False;self.media_available=True
        async def route(request):
            self.calls.append(request.path)
            if request.path=="/api/daemon/status":
                return web.json_response({"state":"running","simulation_enabled":False,
                    "backend_status":{"ready":False,"error":None}})
            if request.path=="/api/media/status":
                return web.json_response({"available":self.media_available,"released":False,"no_media":False})
            if request.path=="/api/media/stop_sound":return web.json_response({"status":"ok"},status=self.stop_status)
            if request.path=="/api/media/play_sound":
                body=await request.json();self.assertEqual(body,{"file":str(self.path.resolve())})
                self.entered.set()
                if self.gate:await self.gate.wait()
                self.calls.append("play_ack");return web.json_response({"status":"ok"})
            if request.path=="/api/volume/current":return web.json_response({"volume":self.volume})
            if request.path=="/api/volume/set":
                level=(await request.json())["volume"]
                if not self.mismatch:self.volume=level
                return web.json_response({"volume":level})
            raise web.HTTPNotFound()
        app=web.Application();app.router.add_route("*","/{path:.*}",route)
        self.server=TestServer(app);await self.server.start_server()
        self.adapter=ReachyAudio(lambda event,**fields:self.events.append({"event":event,**fields}))
        await self.adapter.connect({"url":str(self.server.make_url("/"))})

    async def asyncTearDown(self):
        if self.gate:self.gate.set()
        self.stop_status=200
        await self.adapter.close();await self.server.close();self.tmp.cleanup()

    async def test_connect_uses_actual_stop_ack_despite_stale_ready_snapshot(self):
        self.assertTrue(self.adapter.ready());self.assertIn("/api/media/stop_sound",self.calls)
        self.assertFalse(any("move" in path or "motors" in path or "start" in path for path in self.calls))

    async def test_ack_and_duration_estimate_never_claim_operator_heard_audio(self):
        await self.adapter.play(self.path,"one")
        await asyncio.sleep(0.15)
        self.assertEqual([e["event"] for e in self.events],["device_audio_accepted","device_audio_estimated_completed"])
        self.assertTrue(all(e["hardware_audibility"]=="not_measured" for e in self.events))

    async def test_cancelled_post_is_drained_before_stop_to_prevent_late_play(self):
        self.gate=asyncio.Event();self.calls.clear()
        play=asyncio.create_task(self.adapter.play(self.path,"late"));await self.entered.wait()
        play.cancel()
        with self.assertRaises(asyncio.CancelledError):await play
        stopped=asyncio.create_task(self.adapter.stop());await asyncio.sleep(0.03)
        self.assertNotIn("/api/media/stop_sound",self.calls)
        self.gate.set();await stopped
        self.assertLess(self.calls.index("play_ack"),self.calls.index("/api/media/stop_sound"))
        self.assertFalse(self.adapter.touched)

    async def test_missing_media_and_stop_failure_are_reported(self):
        self.media_available=False
        with self.assertRaises(ValueError):await self.adapter.health()
        self.media_available=True
        await self.adapter.play(self.path,"one");self.stop_status=503
        with self.assertRaises(ValueError):await self.adapter.stop()

    async def test_volume_checks_device_readback(self):
        self.assertEqual(await self.adapter.volume_control(60),60)
        self.mismatch=True
        with self.assertRaises(ValueError):await self.adapter.volume_control(80)


class FakeTransport:
    def __init__(self,sources,selected,emit,failed):self.sources=sources;self.selected=selected;self.connected=False;self.settings=None
    async def connect(self,settings):self.settings=settings;self.connected=True
    async def close(self):self.connected=False
    async def get_volume(self):return 7
    async def set_volume(self,level):return level


class Go2Tests(unittest.IsolatedAsyncioTestCase):
    async def test_persistent_source_stops_without_enabling_computer_audio(self):
        with tempfile.TemporaryDirectory() as folder:
            path=audio_file(folder);events=[]
            adapter=Go2Audio(lambda event,**fields:events.append(event),FakeTransport)
            await adapter.connect({"network":"wired","ip":"192.168.123.161"})
            transport=adapter.transport
            self.assertEqual(transport.selected(),"dog");self.assertFalse(transport.settings["megaphone"])
            await adapter.play(path,"first")
            for _ in range(5):adapter.sources["dog"].render()
            self.assertIn("device_audio_source_completed",events)
            await adapter.stop();await adapter.play(path,"second")
            self.assertIs(transport,adapter.transport)
            await adapter.stop();self.assertFalse(adapter.sources["dog"].busy)
            await adapter.close()


class FakeBody:
    def __init__(self,emit):self.emit=emit;self.connected=False;self.volume=4;self.touched=False;self.played=[];self.stop_fail=False
    async def connect(self,settings):self.connected=True
    def ready(self):return self.connected
    async def play(self,path,request):
        self.touched=True;self.played.append(request)
        self.emit("device_audio_accepted",request_id=request,hardware_audibility="not_measured")
    async def stop(self):
        if self.stop_fail:raise ValueError("no stop acknowledgement")
        self.touched=False;return True
    async def close(self):self.connected=False;self.touched=False
    async def volume_control(self,level=None):return self.volume


class Speech:
    def __init__(self,folder):self.path=audio_file(folder)
    async def synthesize(self,text):return self.path
    async def close(self):pass


class Provider:
    def __init__(self):self.contexts=[]
    async def generate(self,messages):self.contexts.append(messages);return {"text":"继续这个话题。","model":"local-test"}


class RoutingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.router=BodyRouter(self.tmp.name,{"reachy":FakeBody,"go2":FakeBody})
        self.provider=Provider();self.c=WorkshopController(self.tmp.name,self.provider,Speech(self.tmp.name),self.router)
        for body in ("reachy","go2"):
            await self.router.connect(body,{})
            await self.router.tasks[body]
        await self.c.new_session();await self.c.set_output("hardware")
    async def asyncTearDown(self):
        for adapter in self.router.adapters.values():adapter.stop_fail=False
        await self.c.close();self.tmp.cleanup()

    async def test_hardware_switch_preserves_real_memory_and_routes_only_selected_body(self):
        memory=self.c.memory
        await self.c.submit("我的短片叫海风");await self.c.pending
        self.assertEqual(len(self.router.adapters["reachy"].played),1)
        self.assertEqual(self.router.adapters["go2"].played,[])
        await self.c.switch("go2",continue_dialogue=True);await self.c.pending
        self.assertIs(memory,self.c.memory);self.assertIn("海风",str(self.provider.contexts[-1]))
        self.assertEqual(len(self.router.adapters["go2"].played),1)

    async def test_browser_playback_cannot_forge_hardware_completion(self):
        await self.c.submit("测试");await self.c.pending
        request=self.c.request_id
        self.assertFalse(self.c.playback(request,"completed"))
        with self.assertRaises(ValueError):self.c.confirm_audible(request)
        self.c.hardware_event("device_audio_source_completed",body="reachy",request_id=request)
        self.c.confirm_audible(request)
        turn=self.c.memory.get(self.c.audio["turn_id"])
        self.assertEqual(turn.delivery,"operator_confirmed")
        await self.c.stop();self.assertEqual(turn.delivery,"operator_confirmed")

    async def test_offline_hardware_blocks_model_call_instead_of_falling_back(self):
        self.router.adapters["reachy"].connected=False
        with self.assertRaises(ValueError):await self.c.submit("不能额外调用模型")
        self.assertEqual(self.provider.contexts,[])

    async def test_stop_failure_leaves_no_active_body(self):
        self.router.adapters["reachy"].stop_fail=True
        with self.assertRaises(ValueError):await self.c.switch("go2")
        self.assertIsNone(self.c.body);self.assertEqual(self.c.state,"fault")
        self.assertEqual(self.router.adapters["go2"].played,[])

    async def test_connection_lost_cancels_output_and_ignores_late_receipt(self):
        await self.c.submit("测试");await self.c.pending
        request=self.c.request_id
        self.c.hardware_event("device_connection_lost",body="reachy")
        self.c.hardware_event("device_audio_source_completed",body="reachy",request_id=request)
        self.assertEqual(self.c.state,"fault");self.assertIsNone(self.c.body)

    async def test_preview_mode_does_not_send_to_connected_robots(self):
        await self.c.set_output("preview")
        await self.c.submit("电脑排练");await self.c.pending
        self.assertEqual(self.router.adapters["reachy"].played,[])
        self.assertTrue(self.c.snapshot()["simulation"])

    async def test_expired_operator_page_lease_pauses_and_cancels_audio(self):
        await self.c.submit("页面将断开");await self.c.pending
        self.c.client_seen=time.monotonic()-13
        await self.c.check_client_lease()
        self.assertEqual(self.c.state,"paused");self.assertIsNone(self.c.audio)
        self.assertFalse(self.router.adapters["reachy"].touched)

    async def test_cancel_connect_does_not_later_mark_device_ready(self):
        await self.router.disconnect("go2")
        gate=asyncio.Event()
        class SlowBody(FakeBody):
            async def connect(self,settings):await gate.wait();self.connected=True
        self.router.factories["go2"]=SlowBody
        await self.router.connect("go2",{});await asyncio.sleep(0)
        await self.c.stop();gate.set()
        self.assertEqual(self.router.snapshot()["go2"]["state"],"disconnected")

    async def test_log_failure_during_physical_playback_stops_and_requires_new_session(self):
        await self.c.submit("测试日志失败");await self.c.pending
        request=self.c.request_id
        class BrokenLog:
            def open(self,*args,**kwargs):raise OSError("disk full")
        self.c.logfile=BrokenLog()
        self.c.hardware_event("device_audio_started",body="reachy",request_id=request)
        await self.c.cleanup_task
        self.assertEqual(self.c.state,"fault");self.assertIsNone(self.c.body)
        self.assertFalse(self.router.adapters["reachy"].touched)
        await self.c.stop()
        with self.assertRaises(ValueError):await self.c.submit("不能继续输出")
        await self.c.new_session()
        self.assertFalse(self.c.log_error);self.assertEqual(self.c.state,"ready")
