import asyncio
import io
import json
import tempfile
import unittest
import wave
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase, TestServer

from woz.memory import MemoryStore
from woz.providers import ProviderSettings, Providers, ProviderError
from woz.workshop import WorkshopController
from woz.workshop_server import create_workshop_app


def wav_bytes():
    out = io.BytesIO()
    with wave.open(out, "wb") as result:
        result.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        result.writeframes(b"\0\0" * 1600)
    return out.getvalue()


class FakeSpeech:
    def __init__(self, root):
        self.path = Path(root) / "voice.wav"
        self.path.write_bytes(wav_bytes())
    async def synthesize(self, text):
        return self.path
    async def close(self):
        pass


class FakeProvider:
    def __init__(self):
        self.contexts = []
        self.gate = None
        self.ignore_cancel = False
        self.error = False
    async def generate(self, messages):
        self.contexts.append(messages)
        if self.gate:
            try:
                await self.gate.wait()
            except asyncio.CancelledError:
                if not self.ignore_cancel:
                    raise
                await self.gate.wait()
        if self.error:
            raise ProviderError("测试服务失败")
        return {"text":"我们接着聊刚才的事。", "model":"test-only", "provider_request_id":"mock"}
    async def transcribe(self, audio):
        with wave.open(io.BytesIO(audio), "rb") as sample:
            assert sample.getframerate() == 16000
        return {"text":"我在剪一部短片。","model":"test-only-asr"}


class MemoryTests(unittest.TestCase):
    def test_shared_context_keeps_actual_information(self):
        memory = MemoryStore()
        memory.add("user", "我在剪一部短片", "reachy", "qwen_asr")
        memory.add("assistant", "你想讨论哪部分？", "reachy", "model_auto", "preview_completed")
        context = memory.context("Go2", handoff=True)
        self.assertEqual(context[1]["content"], "我在剪一部短片")
        self.assertIn("Go2", context[0]["content"])
        self.assertEqual(len(context), 3)

    def test_correction_does_not_resurrect_old_facts(self):
        memory = MemoryStore()
        turn = memory.add("user", "我的猫叫小黑", "reachy", "keyboard")
        memory.add("assistant", "小黑最近怎么样？", "reachy", "model_auto", "preview_completed")
        memory.edit(turn.id, "我的猫叫小白")
        context = json.dumps(memory.context("Go2"), ensure_ascii=False)
        self.assertIn("小白", context)
        self.assertNotIn("小黑", context)

    def test_delete_removes_input_and_dependent_answers(self):
        memory = MemoryStore()
        removed = memory.add("user", "我住在秘密街", "reachy", "keyboard")
        memory.add("assistant", "秘密街的天气如何？", "reachy", "model_auto", "preview_completed")
        memory.add("user", "聊聊音乐吧", "go2", "keyboard")
        memory.edit(removed.id)
        self.assertNotIn("秘密街", str(memory.context("Go2")))

    def test_unheard_answer_not_assumed_delivered(self):
        memory = MemoryStore()
        memory.add("user", "你好", "reachy", "keyboard")
        memory.add("assistant", "还没播放的内容", "reachy", "model_auto", "ready")
        self.assertEqual(len(memory.context("Go2")), 2)

    def test_system_prompt_does_not_restrict_language(self):
        prompt = MemoryStore.system_prompt("Reachy Mini")
        self.assertIn("不限定语言", prompt)
        self.assertNotIn("简短的中文", prompt)

    def test_new_store_has_new_session_and_empty_memory(self):
        first, second = MemoryStore(), MemoryStore()
        first.add("user", "只属于第一组", "reachy", "keyboard")
        self.assertNotEqual(first.session_id, second.session_id)
        self.assertEqual(second.snapshot(), [])


class ControllerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.provider = FakeProvider()
        self.c = WorkshopController(self.tmp.name, self.provider, FakeSpeech(self.tmp.name))
        await self.c.new_session("TEST")
    async def asyncTearDown(self):
        if self.provider.gate:
            self.provider.gate.set()
        await self.c.close()
        self.tmp.cleanup()

    async def test_model_context_survives_body_switch(self):
        original_memory = self.c.memory
        request = await self.c.submit("我刚做了一部短片")
        await self.c.pending
        self.c.playback(request, "started")
        self.c.playback(request, "completed")
        await self.c.switch("go2", continue_dialogue=True)
        await self.c.pending
        self.assertIs(self.c.memory, original_memory)
        self.assertIn("短片", str(self.provider.contexts[-1]))
        self.assertEqual(self.c.audio["body"], "go2")
        self.assertEqual(self.c.mode, "model_auto")

    async def test_late_response_cannot_commit_after_switch(self):
        self.provider.gate = asyncio.Event()
        self.provider.ignore_cancel = True
        await self.c.submit("这条回复即将过期")
        old = self.c.pending
        await asyncio.sleep(0)
        await self.c.switch("go2")
        self.provider.gate.set()
        await old
        self.assertFalse(any(t.role=="assistant" for t in self.c.memory.turns))
        self.assertIsNone(self.c.audio)

    async def test_takeover_is_explicit_and_keeps_same_memory(self):
        self.provider.error = True
        await self.c.submit("记住我喜欢电影")
        await self.c.pending
        self.assertEqual(self.c.mode, "model_auto")
        self.assertIsNotNone(self.c.error)
        await self.c.takeover()
        await self.c.manual_reply("好，我们聊电影")
        await self.c.pending
        self.c.playback(self.c.request_id, "completed")
        session = self.c.memory.session_id
        await self.c.resume()
        self.provider.error = False
        await self.c.reply()
        await self.c.pending
        self.assertEqual(session, self.c.memory.session_id)
        self.assertIn("喜欢电影", str(self.provider.contexts[-1]))
        self.assertTrue(any(t.source=="woz" for t in self.c.memory.turns))

    async def test_unavailable_target_leaves_no_active_body(self):
        self.c.bodies.available["go2"] = False
        with self.assertRaises(ValueError):
            await self.c.switch("go2")
        self.assertIsNone(self.c.body)
        self.assertEqual(self.c.state, "fault")

    async def test_stop_confirmation_failure_blocks_handoff(self):
        self.c.bodies.stop_confirmed = False
        with self.assertRaises(ValueError):
            await self.c.switch("go2")
        self.assertIsNone(self.c.body)
        self.c.bodies.stop_confirmed = True

    async def test_new_session_does_not_inherit_another_group(self):
        await self.c.submit("第一组的信息")
        await self.c.pending
        old = self.c.memory.session_id
        await self.c.new_session("G2")
        self.assertNotEqual(old, self.c.memory.session_id)
        self.assertEqual(self.c.memory.turns, [])

    async def test_asr_adds_to_same_memory_then_generates(self):
        store = self.c.memory
        await self.c.submit_audio(wav_bytes(), self.c.epoch)
        await self.c.pending
        self.assertIs(store, self.c.memory)
        self.assertEqual(store.turns[0].source, "qwen_asr")
        self.assertIn("短片", str(self.provider.contexts[-1]))

    async def test_audio_from_previous_body_is_rejected(self):
        epoch = self.c.epoch
        await self.c.switch("go2")
        with self.assertRaises(ValueError):
            await self.c.submit_audio(wav_bytes(), epoch)

    async def test_edit_invalidates_pending_response(self):
        self.provider.gate = asyncio.Event()
        self.provider.ignore_cancel = True
        await self.c.submit("旧信息")
        old = self.c.pending
        await asyncio.sleep(0)
        await self.c.edit(self.c.memory.turns[0].id, "新信息")
        self.provider.gate.set()
        await old
        self.assertEqual(len(self.c.memory.turns), 1)
        self.assertIn("新信息", str(self.c.memory.context("Reachy")))


class ProviderTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.calls = []
        self.http_status = 200
        async def reply(request):
            self.calls.append({"body":await request.json(), "auth":request.headers.get("Authorization")})
            if self.http_status != 200:
                return web.json_response({"secret":"must-not-leak"}, status=self.http_status)
            return web.json_response({"id":"provider-1","choices":[{"message":{"content":"识别或回复"},
                                                                     "finish_reason":"stop"}]})
        app = web.Application()
        app.router.add_post("/chat/completions", reply)
        self.server = TestServer(app)
        await self.server.start_server()
        self.settings = ProviderSettings(Path(self.tmp.name)/"providers.private.json")
        self.settings.save({"deepseek_key":"test-deepseek", "qwen_key":"test-qwen",
                            "deepseek_url":str(self.server.make_url("/")),
                            "qwen_url":str(self.server.make_url("/"))})
        self.providers = Providers(self.settings)
    async def asyncTearDown(self):
        await self.server.close()
        self.tmp.cleanup()

    async def test_deepseek_sends_entire_context_not_just_latest_input(self):
        messages = [{"role":"system","content":"身份"},{"role":"user","content":"先前信息"},
                    {"role":"assistant","content":"先前回复"},{"role":"user","content":"继续"}]
        result = await self.providers.generate(messages)
        self.assertEqual(self.calls[-1]["body"]["messages"], messages)
        self.assertFalse(self.calls[-1]["body"]["stream"])
        self.assertEqual(result["provider_request_id"], "provider-1")

    async def test_qwen_receives_base64_audio_in_compatible_format(self):
        await self.providers.transcribe(wav_bytes())
        body = self.calls[-1]["body"]
        data = body["messages"][0]["content"][0]["input_audio"]["data"]
        self.assertTrue(data.startswith("data:audio/wav;base64,"))
        self.assertNotIn("language", body["asr_options"])
        self.assertTrue(body["asr_options"]["enable_itn"])
        self.assertEqual(self.calls[-1]["auth"], "Bearer test-qwen")

    async def test_service_error_does_not_echo_response_or_keys(self):
        self.http_status = 401
        with self.assertRaises(ProviderError) as raised:
            await self.providers.generate([{"role":"user","content":"你好"}])
        self.assertNotIn("must-not-leak", str(raised.exception))
        self.assertNotIn("test-deepseek", str(raised.exception))

    async def test_public_settings_never_return_keys(self):
        public = self.settings.public()
        self.assertTrue(public["deepseek_configured"])
        self.assertNotIn("test-deepseek", json.dumps(public))
        self.assertNotIn("deepseek_key", public)


class WorkshopServerTests(AioHTTPTestCase):
    async def get_application(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.settings = ProviderSettings(Path(self.tmp.name)/"private.json")
        self.controller = WorkshopController(self.tmp.name, FakeProvider(), FakeSpeech(self.tmp.name))
        root = Path(__file__).resolve().parents[1]
        return create_workshop_app(root, "test-token", self.tmp.name, self.controller, self.settings)
    async def tearDownAsync(self):
        await super().tearDownAsync()
        self.tmp.cleanup()
    def headers(self, **extra):
        return {"X-WOZ-Token":"test-token", **extra}

    async def test_auth_and_origin_guard(self):
        response = await self.client.get("/api/workshop/state")
        self.assertEqual(response.status, 403)
        response = await self.client.get("/api/workshop/state",headers=self.headers(Origin="https://elsewhere.invalid"))
        self.assertEqual(response.status, 403)

    async def test_real_http_flow_uses_one_memory_and_rejects_old_audio(self):
        async def command(action, **extra):
            response = await self.client.post("/api/workshop/command",json={"action":action,**extra},headers=self.headers())
            self.assertEqual(response.status,200,await response.text())
            return await response.json()
        await command("new",group="G1")
        result = await command("input",text="我想讨论电影剪辑")
        await self.controller.pending
        first_audio = result["request_id"]
        response = await self.client.get("/api/workshop/audio/"+first_audio,headers=self.headers())
        self.assertEqual(response.status,200)
        await command("switch",body="go2")
        response = await self.client.get("/api/workshop/audio/"+first_audio,headers=self.headers())
        self.assertEqual(response.status,404)
        response = await self.client.get("/api/workshop/state",headers=self.headers())
        state = await response.json()
        self.assertEqual(state["body"],"go2")
        self.assertIn("电影剪辑",state["turns"][0]["text"])

    async def test_settings_keys_not_exposed_in_state(self):
        response = await self.client.post("/api/workshop/settings",json={
            "deepseek_key":"secret-llm", "qwen_key":"secret-asr"},headers=self.headers())
        self.assertEqual(response.status,200)
        response = await self.client.get("/api/workshop/state",headers=self.headers())
        self.assertNotIn("secret-llm",await response.text())
        self.assertNotIn("secret-asr",self.settings.public().values())

    async def test_microphone_upload_requires_matching_body_epoch(self):
        await self.controller.new_session()
        response = await self.client.post("/api/workshop/audio",data=wav_bytes(),
            headers=self.headers(**{"X-Body-Epoch":str(self.controller.epoch-1)}))
        self.assertEqual(response.status,400)
