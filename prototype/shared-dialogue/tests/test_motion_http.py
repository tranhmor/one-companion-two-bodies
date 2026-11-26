import asyncio
from pathlib import Path
import tempfile
from aiohttp.test_utils import AioHTTPTestCase
from woz.providers import ProviderSettings
from woz.workshop import WorkshopController
from woz.workshop_server import create_workshop_app
from test_workshop import FakeProvider, FakeSpeech

class MotionHTTPTests(AioHTTPTestCase):
    async def get_application(self):
        self.temp=tempfile.TemporaryDirectory()
        self.controller=WorkshopController(self.temp.name,FakeProvider(),FakeSpeech(self.temp.name))
        return create_workshop_app(Path(__file__).resolve().parents[1],'test-token',self.temp.name,
                                   self.controller,ProviderSettings(Path(self.temp.name)/'private.json'))
    async def tearDownAsync(self):
        await super().tearDownAsync();self.temp.cleanup()
    async def post(self,path,data):
        return await self.client.post('/api/workshop/'+path,json=data,headers={'X-WOZ-Token':'test-token'})
    async def test_motion_endpoint_rejects_no_auth(self):
        response=await self.client.post('/api/workshop/motion',json={'action':'arm','enabled':True})
        self.assertEqual(response.status,403)
    async def test_catalog_is_safe_default_and_has_exact_selection(self):
        response=await self.client.get('/api/workshop/motion',headers={'X-WOZ-Token':'test-token'})
        state=await response.json()
        self.assertFalse(state['armed']);self.assertFalse(state['busy'])
        self.assertEqual({p['id'] for p in state['presets']},{'furious1','dance1','lonely1','cheerful1','sleep1','head_tilt_roll','simple_nod'})
        self.assertEqual(state['go2_pending'], [])
        self.assertEqual(len(state['go2_presets']),26)
        self.assertEqual(state['go2_presets'][0]['id'],'stretch')
        self.assertFalse(state['go2_armed'])
    async def test_save_reload_and_stop_sequence_via_http(self):
        await self.post('command',{'action':'new','group':'TEST'})
        steps=[{'type':'wait','seconds':2},{'type':'switch','body':'go2'}]
        response=await self.post('motion',{'action':'save','name':'local','steps':steps})
        self.assertEqual(response.status,200)
        self.assertEqual((await response.json())['sequences']['local'],steps)
        response=await self.post('motion',{'action':'run','steps':steps});self.assertEqual(response.status,200)
        await asyncio.sleep(.02)
        response=await self.post('command',{'action':'stop'});self.assertEqual(response.status,200)
        self.assertEqual(self.controller.body,'reachy')
    async def test_unsupported_go2_motion_rejected(self):
        response=await self.post('motion',{'action':'play','preset':'Stretch'})
        self.assertEqual(response.status,400)
    async def test_malformed_command_does_not_start_anything(self):
        response=await self.post('command',[])
        self.assertEqual(response.status,400)

    async def test_input_with_motion_stays_model_generated_and_waits_for_playback(self):
        from unittest.mock import patch
        moved=[]
        async def move(runner,preset,actor):moved.append(preset)
        await self.post('command',{'action':'new','group':'LINK'})
        with patch('woz.motion_runner.MotionRunner._move',move):
            response=await self.post('command',{'action':'input','text':'想去海边。','motion_preset':'simple_nod'})
            self.assertEqual(response.status,200);request=(await response.json())['request_id']
            await self.controller.pending;self.assertEqual(moved,[])
            await self.post('command',{'action':'playback','request_id':request,'phase':'started'})
            for _ in range(20):
                if moved:break
                await asyncio.sleep(.01)
            self.assertEqual(moved,['simple_nod'])
            self.assertEqual(self.controller.memory.turns[-1].source,'model_auto')
            await self.post('command',{'action':'playback','request_id':request,'phase':'completed'})

    async def test_invalid_motion_rejected_before_paid_generation(self):
        await self.post('command',{'action':'new','group':'LINK'})
        response=await self.post('command',{'action':'input','text':'海边','motion_preset':'not-a-preset'})
        self.assertEqual(response.status,400)
        self.assertEqual(self.controller.providers.contexts,[])

    async def test_voice_stop_does_not_cancel_independent_motion(self):
        from unittest.mock import patch
        entered=asyncio.Event();release=asyncio.Event()
        async def move(runner,preset,actor):entered.set();await release.wait()
        await self.post('command',{'action':'new','group':'LINK'})
        with patch('woz.motion_runner.MotionRunner._move',move):
            response=await self.post('motion',{'action':'play','preset':'simple_nod'})
            self.assertEqual(response.status,200);await entered.wait()
            response=await self.post('command',{'action':'voice_stop'})
            self.assertEqual(response.status,200)
            state=await self.client.get('/api/workshop/motion',headers={'X-WOZ-Token':'test-token'})
            self.assertTrue((await state.json())['busy']);release.set()
