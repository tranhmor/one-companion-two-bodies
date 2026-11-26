"""Real controller/memory with fake providers and actuator receipts; no hardware."""
import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from woz.motion_runner import MotionRunner
from woz.go2_catalog import GO2_PRESETS
from woz.workshop import WorkshopController
from test_workshop import FakeProvider,FakeSpeech

class DialogueMotionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.provider=FakeProvider()
        self.controller=WorkshopController(self.temp.name,self.provider,FakeSpeech(self.temp.name))
        await self.controller.new_session('LOCAL-TEST')
        self.runner=MotionRunner(self.controller,self.temp.name)
        self.moves=[]
        async def mini(preset, actor):
            self.moves.append(('reachy',preset));await asyncio.sleep(.02)
        async def go2(preset, actor):
            self.moves.append(('go2',preset));await asyncio.sleep(.02)
        self.runner._move=mini;self.runner._go2_move=go2
    async def asyncTearDown(self):
        await self.runner.stop();await self.controller.close();self.temp.cleanup()
    async def wait_for_move(self):
        for _ in range(100):
            if self.moves:return
            await asyncio.sleep(.005)
        self.fail('No motion during playback')
    async def test_input_waits_for_actual_playback_then_moves_once(self):
        request=await self.controller.submit('今天想去海边玩。')
        await self.runner.follow_reply(request,'simple_nod')
        await self.controller.pending;await asyncio.sleep(.03)
        self.assertEqual(self.moves,[])
        self.controller.playback(request,'started');await self.wait_for_move()
        self.controller.playback(request,'started');await self.runner.task
        self.assertEqual(self.moves,[('reachy','simple_nod')])
        self.assertEqual(self.controller.memory.turns[-1].source,'model_auto')
    async def test_mini_to_go2_to_mini_keeps_memory_and_routes_actions(self):
        memory=self.controller.memory;session=memory.session_id
        for index,(body,preset) in enumerate((('reachy','simple_nod'),('go2','stretch'),('reachy','cheerful1'))):
            if index==0:request=await self.controller.submit('我想去海边晒太阳。')
            else:
                await self.controller.switch(body,True);request=self.controller.request_id
            await self.runner.follow_reply(request,preset);await self.controller.pending
            self.controller.playback(request,'started');await self.runner.task
            self.controller.playback(request,'completed')
            self.assertIs(self.controller.memory,memory);self.assertEqual(memory.session_id,session)
        self.assertEqual(self.moves,[('reachy','simple_nod'),('go2','stretch'),('reachy','cheerful1')])
        self.assertTrue(all('海边' in str(context) for context in self.provider.contexts))
    async def test_stop_before_tts_prevents_late_motion(self):
        self.provider.gate=asyncio.Event()
        request=await self.controller.submit('海边')
        await self.runner.follow_reply(request,'simple_nod')
        await self.runner.stop();self.provider.gate.set();await self.controller.pending
        self.controller.playback(request,'started');await asyncio.sleep(.03)
        self.assertEqual(self.moves,[])
    async def test_failed_model_cannot_trigger_gesture(self):
        self.provider.error=True
        request=await self.controller.submit('海边')
        await self.runner.follow_reply(request,'simple_nod');await self.runner.task
        self.assertEqual(self.moves,[]);self.assertEqual(self.runner.status,'fault')
    async def test_new_session_drops_waiting_gesture(self):
        request=await self.controller.submit('海边')
        await self.runner.follow_reply(request,'simple_nod');await self.controller.pending
        await self.controller.new_session('NEXT');await self.runner.task
        self.assertEqual(self.moves,[]);self.assertEqual(self.runner.status,'stopped')
    async def test_independent_motion_can_overlap_and_outlast_voice_stop(self):
        request=await self.controller.submit('海边');await self.controller.pending
        self.controller.playback(request,'started')
        gate=asyncio.Event();entered=asyncio.Event()
        async def move(preset, actor):entered.set();await gate.wait()
        self.runner._move=move
        await self.runner.start([{'type':'move','preset':'simple_nod'}],independent=True)
        await entered.wait();await self.controller.stop()
        self.assertFalse(self.runner.task.done())
        gate.set();await self.runner.task
        self.assertEqual(self.runner.status,'completed')

class Go2ContractTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from test_motion_runner import Controller
        self.temp=tempfile.TemporaryDirectory();self.controller=Controller();self.controller.body='go2'
        self.runner=MotionRunner(self.controller,self.temp.name)
        self.sent=[]
        async def publish(topic,payload):
            self.sent.append((topic,payload));return {'data':{'header':{'status':{'code':0}}}}
        async def standing():return {'body_height':.32, 'roll':.01}
        async def no_delay(seconds):
            pass
        @asynccontextmanager
        async def watch(bus, receive):
            receive({'imu_state': {'rpy': [.01, 0, 0]}})
            yield
        self.runner._go2_standing=standing
        self.runner.sleep = no_delay
        self.runner._watch_go2 = watch
        bus = SimpleNamespace(publish_request_new=publish)
        self.runner._go2_pubsub=lambda:bus
    async def asyncTearDown(self):self.temp.cleanup()
    async def test_only_official_sdk_actions_use_exact_ids_once(self):
        expected = {'stretch': 1017, 'bow': 1029, 'heart': 1036, 'handshake': 1016,
                    'content': 1020, 'dance1': 1022, 'dance2': 1023}
        self.assertEqual({key: action['api_id'] for key, action in GO2_PRESETS.items()
                          if action['mapping'] == 'official'}, expected)
        for preset, api_id in expected.items():
            self.runner.go2_waiting = False
            self.runner.arm_go2(preset)
            await self.runner._go2_move(preset)
            self.assertEqual(self.sent[-1], ('rt/api/sport/request', {'api_id': api_id, 'parameter': '{}'}))
        self.assertEqual(len(self.sent), len(expected))
    async def test_pose_presets_cannot_run_in_a_sequence(self):
        for preset in ('squat', 'sway', 'twist'):
            self.runner.arm_go2(preset)
            with self.assertRaises(ValueError):
                await self.runner._go2_move(preset, continue_sequence=True)
        self.assertEqual(self.sent,[])

    async def test_agent_call_routes_every_pose_to_fixed_profile_then_settles(self):
        from unittest.mock import AsyncMock
        from woz.response_actions import model_catalog
        self.assertEqual({g['id'] for g in model_catalog('go2')}, set(GO2_PRESETS))
        self.runner.control = 'agent'
        self.runner._settle_go2_pose = AsyncMock()
        for preset in ('squat', 'sway', 'twist'):
            self.runner.go2_waiting = False
            self.sent.clear()
            task = await self.runner.start_call_gesture('go2', preset, lambda: True)
            await task
            self.assertIsNone(self.runner.error)
            self.assertEqual(len(self.sent), 53)
            self.runner._settle_go2_pose.assert_awaited_with(
                self.runner._go2_pubsub(), preset, reference={'body_height': .32, 'roll': .01})

    async def test_expired_call_permission_never_sends_pose(self):
        self.runner.control = 'agent'
        task = await self.runner.start_call_gesture('go2', 'sway', lambda: False)
        self.assertIsNone(task)
        self.assertEqual(self.sent, [])

    async def test_agent_pose_releases_next_motion_only_after_neutral_standing(self):
        @asynccontextmanager
        async def watch(bus, receive):
            receive({'body_height': .32, 'velocity': [0, 0, 0], 'yaw_speed': 0,
                     'imu_state': {'rpy': [0, 0, 0]}, 'error_code': 0})
            yield
        self.runner._watch_go2 = watch
        self.runner.go2_waiting = True
        with patch('woz.motion_runner.GO2_SETTLE_SECONDS', 0):
            await self.runner._settle_go2_pose(self.runner._go2_pubsub(), 'sway')
        self.assertFalse(self.runner.go2_waiting)

    async def test_agent_pose_keeps_observation_gate_for_device_error(self):
        @asynccontextmanager
        async def watch(bus, receive):
            receive({'error_code': 100})
            yield
        self.runner._watch_go2 = watch
        self.runner.go2_waiting = True
        with self.assertRaisesRegex(ValueError, '100'):
            await self.runner._settle_go2_pose(self.runner._go2_pubsub(), 'sway')
        self.assertTrue(self.runner.go2_waiting)

    async def test_fixed_poses_move_only_on_selected_axes_and_return_to_neutral(self):
        expected = {'squat': {'y': .1745}, 'sway': {'x': .2094, 'z': .1256},
                    'twist': {'z': .1745}}
        for preset, peaks in expected.items():
            with self.subTest(preset=preset):
                self.runner.go2_waiting = False
                self.sent.clear()
                self.runner.arm_go2(preset)
                await self.runner._go2_move(preset)
                commands = [payload for topic, payload in self.sent]
                self.assertEqual([p['api_id'] for p in commands], [1002] + [1007] * 52)
                angles = [json.loads(p['parameter']) for p in commands[1:]]
                for axis in ('x', 'y', 'z'):
                    values = [pose[axis] for pose in angles]
                    self.assertEqual(max(values), peaks.get(axis, 0))
                    self.assertEqual(min(values), -peaks.get(axis, 0))
                self.assertEqual(angles[-1], {'x': 0, 'y': 0, 'z': 0})
                self.assertFalse(self.runner.go2_armed)
                self.assertTrue(self.runner.go2_waiting)
                self.assertEqual(self.runner.go2_ack, {'code': 0})

    async def test_sway_exceeding_roll_limit_sends_neutral_and_waits_for_confirmation(self):
        @asynccontextmanager
        async def watch(bus, receive):
            receive({'imu_state': {'rpy': [.25, 0, 0]}})
            yield

        self.runner._watch_go2 = watch
        self.runner.arm_go2('sway')
        with self.assertRaisesRegex(ValueError, '侧倾超过'):
            await self.runner._go2_move('sway')
        commands = [payload for topic, payload in self.sent]
        self.assertEqual([p['api_id'] for p in commands], [1002, 1007])
        self.assertEqual(json.loads(commands[-1]['parameter']), {'x': 0, 'y': 0, 'z': 0})
        self.assertTrue(self.runner.go2_waiting)
    async def test_timeout_does_not_cancel_late_reply_or_retry(self):
        gate=asyncio.Event();done=asyncio.Event();cancelled=[]
        async def publish(topic,payload):
            self.sent.append(payload)
            try:await gate.wait()
            except asyncio.CancelledError:cancelled.append(True);raise
            finally:done.set()
            return {'data':{'header':{'status':{'code':0}}}}
        self.runner._go2_pubsub=lambda:SimpleNamespace(publish_request_new=publish)
        self.runner.go2_armed=True
        with patch('woz.motion_runner.GO2_REPLY_TIMEOUT',.01):await self.runner._go2_move()
        self.assertTrue(self.runner.go2_waiting);self.assertFalse(done.is_set())
        gate.set();await done.wait();await asyncio.sleep(0)
        self.assertEqual(cancelled,[]);self.assertEqual(len(self.sent),1)
