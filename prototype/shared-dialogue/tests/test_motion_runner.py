import asyncio
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from woz.motion_runner import MotionRunner

class Controller:
    def __init__(self, simulation=False):
        self.body='reachy';self.pending=None;self.state='ready';self.mode='model_auto'
        self.memory=SimpleNamespace(session_id='test-session')
        self.bodies=SimpleNamespace(ready=lambda body:True)
        self.preview=simulation;self.events=[]
    def _allowed(self):
        if self.state=='paused':raise ValueError('Paused')
    def simulation(self):return self.preview
    def emit(self,*args,**kwargs):self.events.append((args,kwargs))
    async def switch(self,body,continue_dialogue):self.body=body

class MotionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.calls=[];self.moving=False;self.accepted=asyncio.Event()
        async def request(method,route,body=None):
            self.calls.append((method,route,body))
            if route=='move/running':return [{'uuid':'owned'}] if self.moving else []
            if route=='daemon/status':return {'state':'running'}
            if route.startswith('move/play/'):
                self.moving=True;self.accepted.set();return {'uuid':'owned'}
            if route=='move/stop':
                self.assertEqual(body,{'uuid':'owned'});self.moving=False;return {}
            raise AssertionError(route)
        self.controller=Controller()
        self.runner=MotionRunner(self.controller,Path(self.temp.name),request)
    async def asyncTearDown(self):
        if self.runner.task and not self.runner.task.done():await self.runner.stop()
        self.temp.cleanup()
    async def test_hardware_requires_explicit_arm(self):
        with self.assertRaises(ValueError):await self.runner.start([{'type':'move','preset':'simple_nod'}])
        self.assertEqual(self.calls,[])

    async def test_operator_gesture_is_blocked_in_agent_control(self):
        self.runner.enforce_control = True
        self.runner.armed = True
        with self.assertRaisesRegex(ValueError, 'WoZ'):
            await self.runner.start([{'type': 'move', 'preset': 'simple_nod'}])
        self.assertEqual(self.calls, [])

    async def test_agent_gesture_is_blocked_in_woz_control(self):
        self.runner.enforce_control = True
        self.runner.control = 'woz'
        self.runner.armed = True
        with self.assertRaisesRegex(ValueError, 'WoZ'):
            await self.runner.start([{'type': 'move', 'preset': 'simple_nod'}], actor='agent')
        self.assertEqual(self.calls, [])

    async def test_reply_link_is_blocked_in_agent_control(self):
        self.runner.enforce_control = True
        self.runner.armed = True
        self.controller.epoch = 0
        with self.assertRaisesRegex(ValueError, 'WoZ'):
            await self.runner.follow_reply('reply', 'simple_nod')
        self.assertIsNone(self.runner.task)

    async def test_sequence_without_gestures_can_run_in_agent_control(self):
        self.runner.enforce_control = True
        await self.runner.start([{'type': 'wait', 'seconds': 0}, {'type': 'switch', 'body': 'go2'}])
        await self.runner.task
        self.assertEqual(self.controller.body, 'go2')
        self.assertEqual(self.calls, [])

    async def test_agent_actor_is_recorded_when_reachy_accepts_the_move(self):
        self.runner.enforce_control = True
        self.runner.armed = True
        await self.runner.start([{'type': 'move', 'preset': 'simple_nod'}], actor='agent')
        await asyncio.wait_for(self.accepted.wait(), 1)
        await self.runner.stop()
        accepted = next(fields for name, fields in self.controller.events if name == ('motion_accepted',))
        self.assertEqual(accepted['actor'], 'agent')

    async def test_reply_actor_is_recorded_when_go2_preview_begins(self):
        self.runner.enforce_control = True
        self.controller.preview = True
        self.controller.body = 'go2'
        self.controller.epoch = 0
        self.controller.request_id = 'reply'
        self.controller.error = None
        self.controller.audio = {'request_id': 'reply', 'turn_id': 'reply-turn'}
        self.controller.memory.get = lambda turn: SimpleNamespace(delivery='playing')
        await self.runner.follow_reply('reply', 'stretch', actor='agent')
        await self.runner.task
        preview = next(fields for name, fields in self.controller.events if name == ('go2_motion_preview',))
        self.assertEqual(preview['actor'], 'agent')

    async def test_invalid_go2_grant_leaves_previous_permission_intact(self):
        self.runner.arm_go2('stretch')
        with self.assertRaises(ValueError):
            self.runner.arm_go2('unknown')
        self.assertTrue(self.runner.go2_armed)
        self.assertEqual(self.runner.go2_arm_preset, 'stretch')

    async def test_cancelled_go2_reply_releases_its_unused_single_grant(self):
        self.controller.body = 'go2'
        self.controller.epoch = 0
        self.controller.request_id = 'reply'
        self.controller.error = None
        self.controller.audio = None
        self.runner.arm_go2('stretch')
        await self.runner.follow_reply('reply', 'stretch', revoke_unused_go2_grant=True)
        await self.runner.stop()
        self.assertFalse(self.runner.go2_armed)
        self.assertFalse(self.runner.go2_waiting)

    async def test_failed_go2_preflight_releases_its_unused_single_grant(self):
        self.controller.body = 'go2'
        self.runner.arm_go2('stretch')

        async def unstable():
            raise ValueError('Not standing')

        self.runner._go2_standing = unstable
        await self.runner.start([{'type': 'go2_move', 'preset': 'stretch'}], revoke_unused_go2_grant=True)
        await self.runner.task
        self.assertFalse(self.runner.go2_armed)
        self.assertFalse(self.runner.go2_waiting)

    async def test_entire_sequence_rejected_before_first_motion(self):
        self.runner.armed=True
        with self.assertRaises(ValueError):await self.runner.start([{'type':'move','preset':'simple_nod'},{'type':'switch','body':'go2'},{'type':'move','preset':'furious1'}])
        self.assertEqual(self.calls,[])
    async def test_stop_only_targets_owned_uuid(self):
        self.runner.armed=True
        await self.runner.start([{'type':'move','preset':'simple_nod'}])
        await asyncio.wait_for(self.accepted.wait(),1)
        await self.runner.stop()
        self.assertFalse(self.moving);self.assertEqual(self.runner.status,'stopped')

    async def test_stop_error_rechecks_whether_the_owned_move_already_ended(self):
        for reported, uncertain in (([{"uuid": "external"}], False), ([{"uuid": "owned"}], True), (None, True)):
            with self.subTest(reported=reported):
                calls = []

                async def request(method, route, data=None):
                    calls.append((method, route, data))
                    if route == "move/stop":
                        raise ValueError("Mini 控制服务返回 HTTP 500")
                    if reported is None:
                        raise TimeoutError
                    return reported

                self.runner.request = request
                self.runner.uuid = "owned"
                self.runner.uncertain = False
                await self.runner._cleanup_owned_move()
                self.assertEqual(calls, [("POST", "move/stop", {"uuid": "owned"}), ("GET", "move/running", None)])
                self.assertEqual(self.runner.uncertain, uncertain)
                self.assertEqual(self.runner.uuid, "owned" if uncertain else None)
    async def test_stop_during_acceptance_still_cancels_accepted_move(self):
        release=asyncio.Event();entered=asyncio.Event();original=self.runner.request
        async def delayed(method,route,body=None):
            if route.startswith('move/play/'):
                entered.set();await release.wait()
            return await original(method,route,body)
        self.runner.request=delayed;self.runner.armed=True
        await self.runner.start([{'type':'move','preset':'simple_nod'}])
        await entered.wait();stop=asyncio.create_task(self.runner.stop());await asyncio.sleep(.01)
        release.set();await stop
        self.assertFalse(self.moving)
        self.assertTrue(any(route=='move/stop' for _,route,_ in self.calls))
    async def test_stop_during_preflight_does_not_send_move(self):
        entered = asyncio.Event()
        release = asyncio.Event()
        request = self.runner.request

        async def delayed(method, route, body=None):
            if route == "daemon/status":
                entered.set()
                await release.wait()
            return await request(method, route, body)

        self.runner.request = delayed
        self.runner.armed = True
        await self.runner.start([{"type": "move", "preset": "simple_nod"}])
        await asyncio.wait_for(entered.wait(), 1)
        self.runner.cancel.set()
        release.set()
        await self.runner.task
        self.assertEqual(self.runner.status, "stopped")
        self.assertFalse(any(method == "POST" for method, _, _ in self.calls))
    async def test_unknown_acceptance_blocks_following_actions(self):
        async def failing(method,route,body=None):
            if route=='move/running':return []
            if route=='daemon/status':return {'state':'running'}
            raise asyncio.TimeoutError()
        self.runner.request=failing;self.runner.armed=True
        await self.runner.start([{'type':'move','preset':'simple_nod'}]);await self.runner.task
        self.assertTrue(self.runner.uncertain)
        with self.assertRaises(ValueError):await self.runner.stop()
        with self.assertRaises(ValueError):await self.runner.start([{'type':'wait','seconds':0}])
        await self.runner.reconcile();self.assertFalse(self.runner.uncertain)
    async def test_external_move_is_not_stopped(self):
        self.moving=True;self.runner.armed=True
        await self.runner.start([{'type':'move','preset':'simple_nod'}]);await self.runner.task
        self.assertEqual(self.runner.status,'fault')
        self.assertFalse(any(method=='POST' for method,_,_ in self.calls))
    async def test_preview_never_calls_robot(self):
        self.controller.preview=True
        await self.runner.start([{'type':'wait','seconds':0},{'type':'move','preset':'simple_nod'}])
        await asyncio.sleep(.01);await self.runner.stop()
        self.assertEqual(self.calls,[])
    async def test_sequences_persist_locally(self):
        steps=[{'type':'wait','seconds':1},{'type':'switch','body':'go2'}]
        await self.runner.save('排练',steps)
        loaded=MotionRunner(self.controller,Path(self.temp.name),self.runner.request)
        self.assertEqual(loaded.sequences['排练'],steps)
    async def test_stop_prevents_later_body_switch(self):
        self.controller.preview=True
        await self.runner.start([{'type':'wait','seconds':5},{'type':'switch','body':'go2'}])
        await asyncio.sleep(.01)
        await self.runner.stop()
        self.assertEqual(self.controller.body,'reachy')
    async def test_changed_session_blocks_later_step(self):
        self.controller.preview=True
        await self.runner.start([{'type':'wait','seconds':.05},{'type':'switch','body':'go2'}])
        await asyncio.sleep(.01)
        self.controller.memory.session_id='different'
        await self.runner.task
        self.assertEqual(self.runner.status,'fault')
        self.assertEqual(self.controller.body,'reachy')
    async def test_invalid_go2_motor_and_untrusted_payloads_rejected(self):
        for steps in [[{'type':'move','preset':'Stretch'}],[{'type':'move','preset':{}}],[{'type':'wait','seconds':True}],[{'type':'wait','seconds':float('nan')}],[{'type':'say','text':''}]]:
            with self.assertRaises(ValueError):self.runner.validate(steps)

    async def test_go2_requires_own_permission_and_correct_body(self):
        self.controller.body='go2'
        with self.assertRaises(ValueError):
            await self.runner.start([{'type':'go2_move','preset':'stretch'}])
        self.runner.go2_armed=True;self.controller.body='reachy'
        with self.assertRaises(ValueError):
            await self.runner.start([{'type':'go2_move','preset':'stretch'}])
        self.assertEqual(self.calls,[])

    async def test_go2_can_be_followed_by_other_steps(self):
        self.runner.validate([{'type':'go2_move','preset':'stretch'},{'type':'switch','body':'reachy'}])
        with self.assertRaises(ValueError):
            self.runner.validate([{'type':'go2_move','preset':'Heart'}])

    async def test_go2_sends_once_then_blocks_until_observed(self):
        sent=[]
        async def publish(topic, payload):
            sent.append((topic,payload))
            await asyncio.sleep(.01)
            return {'data':{'header':{'status':{'code':0}}}}
        async def standing():return {'body_height':.32}
        self.runner._go2_standing=standing
        self.runner._go2_pubsub=lambda:SimpleNamespace(publish_request_new=publish)
        self.controller.body='go2';self.runner.go2_armed=True
        await self.runner.start([{'type':'go2_move','preset':'stretch'}], independent=True);await self.runner.task
        self.assertEqual(sent,[('rt/api/sport/request',{'api_id':1017,'parameter':'{}'})])
        self.assertEqual(self.runner.status,'awaiting_observation')
        self.assertFalse(self.runner.go2_armed)
        with self.assertRaises(ValueError):await self.runner.start([{'type':'wait','seconds':0}])
        await self.runner.confirm_go2()
        self.assertFalse(self.runner.go2_waiting)
        self.assertEqual(self.runner.status,'completed')

    async def test_go2_bad_standing_sends_nothing(self):
        async def standing():raise ValueError('Not standing')
        self.runner._go2_standing=standing
        self.runner._go2_pubsub=lambda:self.fail('Must not publish')
        self.controller.body='go2';self.runner.go2_armed=True
        await self.runner.start([{'type':'go2_move','preset':'stretch'}], independent=True);await self.runner.task
        self.assertEqual(self.runner.status,'fault')
        self.assertFalse(self.runner.go2_waiting)

    async def test_go2_stop_during_rpc_does_not_cancel_or_repeat_request(self):
        entered=asyncio.Event();release=asyncio.Event();sent=[]
        async def publish(topic,payload):
            sent.append(payload);entered.set();await release.wait()
            return {'data':{'header':{'status':{'code':0}}}}
        async def standing():return {'body_height':.32}
        self.runner._go2_standing=standing
        self.runner._go2_pubsub=lambda:SimpleNamespace(publish_request_new=publish)
        self.controller.body='go2';self.runner.go2_armed=True
        await self.runner.start([{'type':'go2_move','preset':'stretch'}], independent=True);await entered.wait()
        stopped=asyncio.create_task(self.runner.stop());await asyncio.sleep(.01);release.set()
        with self.assertRaises(ValueError):await stopped
        self.assertEqual(len(sent),1)
        self.assertTrue(self.runner.go2_waiting)

    async def test_go2_preview_sends_no_hardware_request(self):
        self.controller.preview=True;self.controller.body='go2'
        self.runner._go2_pubsub=lambda:self.fail('No hardware in preview')
        await self.runner.start([{'type':'go2_move','preset':'stretch'}]);await self.runner.task
        self.assertFalse(self.runner.go2_waiting)
        self.assertEqual(self.runner.status,'completed')

    async def test_unobserved_is_not_recorded_as_completed(self):
        async def standing():return {'body_height':.32}
        self.runner._go2_standing=standing;self.runner.go2_waiting=True
        await self.runner.clear_go2_unobserved()
        self.assertFalse(self.runner.go2_waiting)
        self.assertEqual(self.runner.status,'idle')
        self.assertEqual(self.controller.events[-1][1]['physical_completion'],'not_observed')

    async def test_move_say_waits_for_audio_source_and_overlaps_motion(self):
        started=asyncio.Event();moving=asyncio.Event()
        self.controller.audio=None
        self.controller.memory.get=lambda _:SimpleNamespace(delivery='playing')
        async def say(text):
            await asyncio.sleep(.01)
            self.controller.audio={'turn_id':'voice'};self.controller.state='speaking'
            started.set()
            await moving.wait()
        async def move(preset, actor):
            self.assertTrue(started.is_set());self.assertEqual(preset,'simple_nod')
            self.assertEqual(self.controller.state,'speaking');moving.set()
        self.runner._say=say;self.runner._move=move
        await self.runner._move_say({'body':'reachy','preset':'simple_nod','text':'海边'})
        self.assertTrue(moving.is_set())

    async def test_voice_failure_prevents_motor_command(self):
        self.controller.audio=None
        async def say(text):raise ValueError('TTS unavailable')
        async def stop():pass
        self.controller.stop=stop;self.runner._say=say
        self.runner._move=lambda preset, actor:self.fail('Must not move before voice')
        with self.assertRaises(ValueError):
            await self.runner._move_say({'body':'reachy','preset':'simple_nod','text':'海边'})

    async def test_spoken_go2_step_can_be_followed_by_other_steps(self):
        valid={'type':'move_say','body':'go2','preset':'stretch','text':'去海边运动'}
        self.runner.validate([valid,{'type':'wait','seconds':1}])
        with self.assertRaises(ValueError):self.runner.validate([{**valid,'preset':'Heart'}])

    def go2_sequence_transport(self, *, move=True, reply_code=0):
        topic = 'rt/lf/sportmodestate'
        sent = []
        subscribers = {}
        arrived = asyncio.Event()

        def sample(height=.32, **status):
            subscribers[topic]({'data': {'body_height': height, 'velocity': [0, 0, 0], 'yaw_speed': 0, **status}})

        def subscribe(key, callback):
            subscribers[key] = callback
            sample()

        async def publish(key, payload):
            sent.append((key, payload))
            if move:
                sample(.27)
            sample()
            arrived.set()
            return {'data': {'header': {'status': {'code': reply_code}}}}

        pubsub = SimpleNamespace(
            subscriptions=subscribers, subscribe=subscribe, unsubscribe=subscribers.pop,
            publish_request_new=publish)
        self.runner._go2_pubsub = lambda: pubsub
        self.controller.body = 'go2'
        self.runner.go2_armed = True
        return sample, arrived, sent, subscribers

    async def test_go2_sequence_continues_to_mini_after_verified_settling(self):
        sample, arrived, sent, subscribers = self.go2_sequence_transport()
        self.runner.arm_go2('heart')
        self.runner.armed = True

        async def move_mini(preset, actor):
            self.assertTrue(self.runner.armed)
            self.assertEqual(self.controller.body, 'reachy')
            self.assertEqual(preset, 'simple_nod')
            self.controller.emit('test_mini_motion')

        self.runner._move = move_mini
        with patch('woz.motion_runner.GO2_SETTLE_SECONDS', .03):
            await self.runner.start([{'type': 'go2_move', 'preset': 'heart'},
                                     {'type': 'switch', 'body': 'reachy'},
                                     {'type': 'move', 'preset': 'simple_nod'}])
            await asyncio.wait_for(arrived.wait(), 1)
            self.assertEqual(self.controller.body, 'go2')
            for _ in range(6):
                await asyncio.sleep(.015)
                if subscribers:
                    sample()
            await asyncio.wait_for(self.runner.task, 1)
        self.assertEqual(self.runner.status, 'completed')
        self.assertFalse(self.runner.go2_waiting)
        self.assertFalse(self.runner.go2_armed)
        self.assertEqual(sent, [('rt/api/sport/request', {'api_id': 1036, 'parameter': '{}'})])
        self.assertFalse(any(event == ('go2_motion_observed',) for event, _ in self.controller.events))
        self.assertIn((('test_mini_motion',), {}), self.controller.events)
        self.assertEqual(subscribers, {})

    async def test_go2_sequence_with_only_ack_and_standing_telemetry_stops(self):
        sample, arrived, sent, subscribers = self.go2_sequence_transport(move=False)
        with patch('woz.motion_runner.GO2_SETTLE_TIMEOUT', .14), \
             patch('woz.motion_runner.GO2_SETTLE_SECONDS', .03):
            await self.runner.start([{'type': 'go2_move', 'preset': 'stretch'},
                                     {'type': 'switch', 'body': 'reachy'}])
            await asyncio.wait_for(arrived.wait(), 1)
            for _ in range(6):
                await asyncio.sleep(.015)
                if subscribers:
                    sample()
            await asyncio.wait_for(self.runner.task, 1)
        self.assertEqual(self.controller.body, 'go2')
        self.assertTrue(self.runner.go2_waiting)
        self.assertEqual(self.runner.status, 'fault')
        self.assertEqual(len(sent), 1)

    async def test_spoken_go2_sequence_waits_for_speech_and_settling(self):
        sample, arrived, sent, subscribers = self.go2_sequence_transport()
        finish_speech = asyncio.Event()
        self.controller.memory.get = lambda _: SimpleNamespace(delivery='playing')
        self.controller.audio = None

        async def say(text):
            self.controller.audio = {'turn_id': 'voice'}
            self.controller.state = 'speaking'
            await finish_speech.wait()

        self.runner._say = say
        with patch('woz.motion_runner.GO2_SETTLE_SECONDS', .03):
            await self.runner.start([{'type': 'move_say', 'body': 'go2', 'preset': 'stretch', 'text': '早上好'},
                                     {'type': 'switch', 'body': 'reachy'}])
            await asyncio.wait_for(arrived.wait(), 1)
            for _ in range(9):
                await asyncio.sleep(.015)
                if subscribers:
                    sample()
            self.assertFalse(self.runner.go2_waiting)
            self.assertEqual(self.controller.body, 'go2')
            finish_speech.set()
            await asyncio.wait_for(self.runner.task, 1)
        self.assertEqual(self.runner.status, 'completed')
        self.assertEqual(self.controller.body, 'reachy')
        self.assertEqual(len(sent), 1)

    async def test_go2_sequence_rejects_non_success_reply_even_with_motion(self):
        for code in (False, 1):
            with self.subTest(code=code):
                _, _, sent, subscribers = self.go2_sequence_transport(reply_code=code)
                await self.runner.start([{'type': 'go2_move', 'preset': 'stretch'},
                                         {'type': 'switch', 'body': 'reachy'}])
                await asyncio.wait_for(self.runner.task, 1)
                self.assertEqual(self.runner.status, 'fault')
                self.assertEqual(self.controller.body, 'go2')
                self.assertEqual(len(sent), 1)
                self.assertEqual(subscribers, {})
                await self.runner.confirm_go2()
                self.assertEqual(self.runner.status, 'stopped')
                self.assertEqual(self.controller.body, 'go2')

    async def test_go2_sequence_stop_cancels_following_steps_without_resend(self):
        _, arrived, sent, subscribers = self.go2_sequence_transport()
        await self.runner.start([{'type': 'go2_move', 'preset': 'stretch'},
                                 {'type': 'switch', 'body': 'reachy'}])
        await asyncio.wait_for(arrived.wait(), 1)
        with self.assertRaisesRegex(ValueError, '后续步骤已取消'):
            await self.runner.stop()
        self.assertEqual(self.controller.body, 'go2')
        self.assertTrue(self.runner.go2_waiting)
        self.assertEqual(len(sent), 1)
        self.assertEqual(subscribers, {})

    async def test_go2_sequence_stops_even_if_device_fault_clears(self):
        sample, arrived, sent, _ = self.go2_sequence_transport()
        await self.runner.start([{'type': 'go2_move', 'preset': 'stretch'},
                                 {'type': 'switch', 'body': 'reachy'}])
        await asyncio.wait_for(arrived.wait(), 1)
        sample(error_code=7)
        sample(error_code=0)
        await asyncio.wait_for(self.runner.task, 1)
        self.assertEqual(self.controller.body, 'go2')
        self.assertTrue(self.runner.go2_waiting)
        self.assertEqual(self.runner.status, 'fault')
        self.assertIn('（7）', self.runner.error)
        self.assertEqual(len(sent), 1)

    async def test_go2_sequence_checks_single_use_grant_before_playing(self):
        _, _, sent, _ = self.go2_sequence_transport()
        step = {'type': 'go2_move', 'preset': 'stretch'}
        with self.assertRaisesRegex(ValueError, '最多包含一步'):
            await self.runner.start([step, step])
        self.assertTrue(self.runner.go2_armed)
        self.assertEqual(sent, [])
