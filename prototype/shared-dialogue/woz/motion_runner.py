"""Explicit gestures, speech overlap and serialized body handoff."""
import asyncio
import json
import math
import time
from contextlib import asynccontextmanager, suppress
from pathlib import Path
import aiohttp
from .go2_catalog import (GO2_DEFAULTS, GO2_MOVE_STEPS, GO2_POSE_KEYFRAMES, GO2_POSES,
                          GO2_PRESETS, GO2_STANCES)
from .go2_pose import play_keyframes, play_move_step, play_pose, play_stance
from .mini_catalog import MINI_ACTIONS, MINI_DEFAULTS, MINI_LIBRARIES, PRESETS

# Studio custom poses: interface degrees → robot radians, x-forward / y-left / z-up convention.
# Mini directions are as the user facing it sees them: + 抬头, + head / body toward the user's
# left (the robot's right, negative yaw), + tilt toward the user's left (positive roll).
# Go2 directions are the dog's own: + 前端抬起 (negative pitch), + 向右倾, + 向左转.
# Flip a sign here if the robot moves the other way in the field check.
MINI_SIGNS = {'pitch': -1, 'yaw': -1, 'roll': 1, 'body_yaw': -1, 'left': 1, 'right': 1}
# The daemon takes [right_antenna, left_antenna]; the robot's right antenna is on the user's left.
MINI_ANTENNA_ORDER = ('left', 'right')
GO2_SIGNS = {'pitch': -1, 'roll': 1, 'yaw': 1}
GO2_ROLL_GUARD = .26  # rad from the starting roll; beyond this a custom pose returns to neutral
STUDIO_REST_SECONDS = .6

GO2_REPLY_TIMEOUT = 12
GO2_SETTLE_TIMEOUT = 5
GO2_SETTLE_SECONDS = .8
GO2_SAMPLE_MAX_GAP = .35
GO2_HEIGHT_TOLERANCE = .025
GO2_FOOT_SPEED_LIMIT = .12
IDLE_ANTENNA_STEP = .045
IDLE_ANTENNA_SECONDS = .65

class MotionRunner:
    def __init__(self, controller, runtime, request=None, *, enforce_control=False):
        self.controller = controller
        self.request = request or self._http
        self.file = Path(runtime) / 'motion-sequences.local.json'
        self.mini_featured_file = Path(runtime) / 'mini-featured.local.json'
        self.mini_featured = list(MINI_DEFAULTS)
        if self.mini_featured_file.exists():
            try:
                saved = json.loads(self.mini_featured_file.read_text(encoding='utf-8'))
                if isinstance(saved, list):
                    self.mini_featured = list(dict.fromkeys(key for key in saved
                                                            if isinstance(key, str) and key in PRESETS))
            except (OSError, ValueError):
                pass
        self.go2_featured_file = Path(runtime) / 'go2-featured.local.json'
        self.go2_featured = list(GO2_DEFAULTS)
        if self.go2_featured_file.exists():
            try:
                saved = json.loads(self.go2_featured_file.read_text(encoding='utf-8'))
                if isinstance(saved, list):
                    self.go2_featured = list(dict.fromkeys(key for key in saved
                                                           if isinstance(key, str) and key in GO2_PRESETS))
            except (OSError, ValueError):
                pass
        self.go2_move_allowed = False
        self.task = None
        self.cancel = asyncio.Event()
        self.lock = asyncio.Lock()
        self.go2_telemetry_lock = asyncio.Lock()
        self.armed = False
        self.go2_armed = False
        self.auto_permit = False
        self.go2_waiting = False
        self.go2_ack = None
        self.go2_arm_preset = 'stretch'
        self.go2_last_preset = None
        self.kind = 'sequence'
        # Who drives gestures: 'agent' (automatic; operator buttons locked) or 'woz' (manual).
        # Independent of the dialogue mode, so it never ends a realtime call.
        self.control = 'agent'
        self.agent_allowed = True  # the workshop server turns this off (Agent motion frozen)
        self.enforce_control = enforce_control
        self.uncertain = False
        self.uuid = None
        self.status = 'idle'
        self.error = None
        self.step = None
        self.last_seen = time.monotonic()
        self.sequences = {}
        if self.file.exists():
            for name, steps in json.loads(self.file.read_text(encoding='utf-8')).items():
                self.validate(steps)
                self.sequences[name] = steps

    async def set_mini_featured(self, enabled, *, preset=None):
        if type(enabled) is not bool or (preset is not None and (not isinstance(preset, str) or preset not in PRESETS)):
            raise ValueError('请选择有效的 Mini 动作和启用状态')
        async with self.lock:
            current = set(self.mini_featured)
            requested = set(PRESETS) if preset is None else {preset}
            selected = current | requested if enabled else current - requested
            if current == selected:
                return
            featured = [key for key in PRESETS if key in selected]
            self._save_featured_file(self.mini_featured_file, featured)
            self.mini_featured = featured

    async def set_go2_featured(self, enabled, *, preset=None):
        if type(enabled) is not bool or (preset is not None and (not isinstance(preset, str) or preset not in GO2_PRESETS)):
            raise ValueError('请选择有效的 Go2 动作和启用状态')
        async with self.lock:
            current = set(self.go2_featured)
            requested = set(GO2_PRESETS) if preset is None else {preset}
            selected = current | requested if enabled else current - requested
            if current == selected:
                return
            featured = [key for key in GO2_PRESETS if key in selected]
            self._save_featured_file(self.go2_featured_file, featured)
            self.go2_featured = featured

    async def set_featured(self, body, presets):
        if body not in ('reachy', 'go2') or not isinstance(presets, list):
            raise ValueError('请选择有效的身体和动作列表')
        valid = PRESETS if body == 'reachy' else GO2_PRESETS
        if any(not isinstance(key, str) or key not in valid for key in presets):
            raise ValueError('动作列表中包含未知动作')
        ordered = [key for key in valid if key in set(presets)]
        async with self.lock:
            if body == 'reachy':
                self._save_featured_file(self.mini_featured_file, ordered)
                self.mini_featured = ordered
            else:
                self._save_featured_file(self.go2_featured_file, ordered)
                self.go2_featured = ordered

    @staticmethod
    def _save_featured_file(path, featured):
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps(featured, ensure_ascii=False), encoding='utf-8')
        temporary.replace(path)

    def require_mini_featured(self, preset):
        if preset not in self.mini_featured:
            raise ValueError('Mini 的 Agent 只能执行已启用的动作')

    async def _http(self, method, route, body=None):
        url = self.controller.bodies.configs['reachy']['url']
        async with aiohttp.ClientSession(trust_env=False, timeout=aiohttp.ClientTimeout(total=6)) as client:
            async with client.request(method, url + '/api/' + route, json=body) as response:
                if response.status != 200:
                    if response.status == 404 and route == 'move/stop':
                        return {}
                    raise ValueError('Mini 控制服务返回 HTTP ' + str(response.status))
                return await response.json()

    def snapshot(self):
        return {'status': self.status, 'error': self.error, 'step': self.step,
                'armed': self.armed, 'go2_armed':self.go2_armed,
                'auto_permit': self.auto_permit,
                'go2_move_allowed': self.go2_move_allowed,
                'go2_waiting':self.go2_waiting, 'go2_ack':self.go2_ack,
                'go2_arm_preset':self.go2_arm_preset,'go2_last_preset':self.go2_last_preset,
                'kind':self.kind, 'control':self.control, 'agent_allowed':self.agent_allowed,
                'uncertain': self.uncertain,
                'busy': bool(self.task and not self.task.done()), 'sequences': self.sequences,
                'mini_featured': list(self.mini_featured),
                'go2_featured': list(self.go2_featured),
                'presets': [{'id': key, 'emoji': PRESETS[key][0], 'group': PRESETS[key][1], 'seconds': PRESETS[key][2]}
                            for key in MINI_DEFAULTS],
                'go2_presets':[{'id':key,**value} for key,value in GO2_PRESETS.items()],
                'go2_pending':[value['label'] for value in GO2_PRESETS.values() if value['api_id'] is None]}

    def allows_independent_voice(self):
        sequence_running = self.kind == 'sequence' and self.task and not self.task.done()
        # A studio expression is rehearsed inside the conversation: talking does not stop it.
        return self.kind in ('independent', 'studio') or (self.go2_waiting and not sequence_running)

    @staticmethod
    def validate(steps):
        if not isinstance(steps, list) or not 1 <= len(steps) <= 30:
            raise ValueError('片段需要 1–30 个步骤')
        total = 0
        for step in steps:
            if not isinstance(step, dict):
                raise ValueError('步骤格式无效')
            kind = step.get('type')
            if kind == 'move' and set(step) == {'type', 'preset'} and isinstance(step['preset'], str) and step['preset'] in PRESETS:
                total += PRESETS[step['preset']][2]
            elif kind == 'wait' and set(step) == {'type', 'seconds'} and type(step['seconds']) in (int, float) and 0 <= step['seconds'] <= 30:
                total += step['seconds']
            elif kind == 'switch' and set(step) == {'type', 'body'} and step['body'] in ('reachy', 'go2'):
                pass
            elif kind == 'say' and set(step) == {'type', 'text'} and isinstance(step['text'], str) and 0 < len(step['text'].strip()) <= 200:
                total += 30
            elif (kind == 'go2_move' and set(step)=={'type','preset'}
                  and isinstance(step['preset'],str) and step['preset'] in GO2_PRESETS):
                total += 20
            elif (kind=='move_say' and set(step)=={'type','body','preset','text'}
                  and isinstance(step['text'],str) and 0<len(step['text'].strip())<=200
                  and ((step['body']=='reachy' and isinstance(step['preset'],str) and step['preset'] in PRESETS)
                       or (step['body']=='go2' and isinstance(step['preset'],str) and step['preset'] in GO2_PRESETS))):
                total += 50
            else:
                raise ValueError('步骤或动作不在已定义清单中')
        if total > 180:
            raise ValueError('片段预计过长，请分成更短的片段')

    async def save(self, name, steps):
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60:
            raise ValueError('请填写 1–60 字片段名称')
        self.validate(steps)
        async with self.lock:
            if self.task and not self.task.done():
                raise ValueError('先停止当前片段再保存')
            updated = {**self.sequences, name.strip(): steps}
            self.file.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.file.with_suffix('.tmp')
            temporary.write_text(json.dumps(updated, ensure_ascii=False, indent=2), encoding='utf-8')
            temporary.replace(self.file)
            self.sequences = updated

    def _is_preview(self, body=None):
        try:
            return self.controller.simulation(body)
        except TypeError:
            return self.controller.simulation()

    def check(self, needs_arm=False):
        self.controller._allowed()
        if self.uncertain:
            raise ValueError('前一次指令结果未知，请先核对 Mini 运行任务')
        if self.go2_waiting:
            raise ValueError('Go2 动作已发送，须现场确认完成及站稳；不会自动重发')
        if needs_arm and not self._is_preview('reachy') and not self.armed and not self.auto_permit:
            raise ValueError('请先勾选允许本轮 Mini 实机动作')

    def require_go2_link(self):
        bodies=self.controller.bodies
        if (getattr(bodies, 'go2_on_speaker', lambda: False)()
                and not getattr(bodies, 'go2_motion_link', lambda: False)()):
            raise ValueError('Go2 声音走本机音箱且没有连接动作链路，工作台不发送 Go2 动作；'
                             '请在设备页勾选“同时连接机器狗以发送动作”后重新连接，或用手柄遥控')

    def require_control(self, actor):
        if actor not in ('operator', 'agent', 'dialogue'):
            raise ValueError('动作来源无效')
        if actor == 'agent' and self.control != 'agent':
            raise ValueError('WoZ 人工控制中：Agent 不能发动作')
        if actor != 'agent' and self.control != 'woz':
            raise ValueError('动作由 Agent 控制：先打开 WoZ 人工控制')

    def arm_go2(self, preset):
        self.check()
        if not self._is_preview('go2'):
            self.require_go2_link()
        if self.task and not self.task.done():
            raise ValueError('先停止当前片段')
        if not isinstance(preset, str) or preset not in GO2_PRESETS or GO2_PRESETS[preset]['api_id'] is None:
            raise ValueError('该动作没有对应的 Unitree 官方 SDK 指令')
        if not self._is_preview('go2') and GO2_PRESETS[preset].get('mapping') == 'move' and not self.go2_move_allowed:
            raise ValueError('微步移动需先确认场地空旷并打开「允许 Go2 微步位移」开关')
        self.go2_armed = True
        self.go2_arm_preset = preset

    def preflight_preset(self, body, preset):
        self.check(body=='reachy')
        if body=='reachy':
            if preset not in PRESETS:
                raise ValueError('未知 Mini 动作')
        elif body=='go2' and preset in GO2_PRESETS:
            if self._is_preview('go2'):
                return
            self.require_go2_link()
            if GO2_PRESETS[preset]['api_id'] is None:
                raise ValueError('该动作没有对应的 Unitree 官方 SDK 指令，只能电脑预演')
            if GO2_PRESETS[preset].get('mapping') == 'move' and not self.go2_move_allowed:
                raise ValueError('微步移动需先确认场地空旷并打开「允许 Go2 微步位移」开关')
            if not self.auto_permit and (not self.go2_armed or self.go2_arm_preset!=preset):
                raise ValueError('请为选定的 Go2 动作单独授予本轮许可')
        else:
            raise ValueError('当前身体或动作无效')

    async def start(self, steps, independent=False, *, actor='operator', revoke_unused_go2_grant=False):
        self.validate(steps)
        async with self.lock:
            if self.task and not self.task.done():
                raise ValueError('当前片段仍在执行，请先停止')
            needs_arm = any(step['type']=='move' or (step['type']=='move_say' and step['body']=='reachy') for step in steps)
            go2_steps = sum(step['type']=='go2_move' or (step['type']=='move_say' and step['body']=='go2') for step in steps)
            if self.enforce_control and (needs_arm or go2_steps):
                self.require_control(actor)
            self.check(needs_arm)
            if go2_steps > 1 and not self._is_preview('go2'):
                raise ValueError('Go2 许可为单次使用，实机编排每轮最多包含一步 Go2 动作')
            if not independent and self.controller.pending and not self.controller.pending.done():
                raise ValueError('请等待当前语音结束或先停止')
            if not independent and self.controller.state == 'speaking':
                raise ValueError('当前语音正在播放')
            # Check the entire plan before sending the first movement.
            body = self.controller.body
            for step in steps:
                if step['type'] == 'switch':
                    body = step['body']
                    if not self.controller.bodies.ready(body):
                        raise ValueError('片段目标身体未连接')
                elif step['type'] == 'move' and body != 'reachy':
                    raise ValueError('Mini 预设只能用于当前 Mini 身体')
                elif step['type'] == 'go2_move' and body != 'go2':
                    raise ValueError('Go2 动作只能用于当前 Go2 身体')
                elif step['type']=='move_say' and body!=step['body']:
                    raise ValueError('动作与语音步骤的身体不匹配')
                if step['type']=='go2_move' or (step['type']=='move_say' and body=='go2'):
                    if (step['preset'] in GO2_POSES or step['preset'] in GO2_POSE_KEYFRAMES) and not independent:
                        raise ValueError('原地姿态组合请独立执行或由实时通话 Agent 选择')
                    self.preflight_preset('go2', step['preset'])
            self.cancel = asyncio.Event()
            self.kind = 'independent' if independent else 'sequence'
            self.status, self.error = 'running', None
            self.task = asyncio.create_task(self._run(
                steps, self.controller.memory.session_id, needs_arm, actor=actor, continue_sequence=not independent,
                revoke_unused_go2_grant=revoke_unused_go2_grant))

    async def sleep(self, seconds):
        try:
            await asyncio.wait_for(self.cancel.wait(), seconds)
        except asyncio.TimeoutError:
            pass

    async def start_call_gesture(self, body, preset, allowed):
        """Only called by the live agent with a turn-bound permission check."""
        async with self.lock:
            self.require_control('agent')
            self.check()
            if not allowed() or self.task and not self.task.done():
                return None
            if body == 'reachy' and preset not in PRESETS:
                raise ValueError('未知 Mini 动作')
            if body == 'reachy':
                self.require_mini_featured(preset)
            if body == 'go2' and not GO2_PRESETS.get(preset, {}).get('api_id'):
                raise ValueError('Go2 动作未接入')
            self.cancel = asyncio.Event()
            self.kind, self.status, self.error = 'independent', 'running', None
            self.task = asyncio.create_task(self._call_gesture(body, preset, allowed))
            return self.task

    async def start_call_idle(self, allowed):
        async with self.lock:
            self.require_control('agent')
            self.check()
            if not allowed() or self.task and not self.task.done():
                return None
            self.cancel = asyncio.Event()
            self.kind, self.status, self.error = 'call_idle', 'running', None
            self.task = asyncio.create_task(self._call_idle(allowed))
            return self.task

    async def _call_idle(self, allowed):
        try:
            if not allowed() or not await self._mini_ready():
                return
            home = await self.request('GET', 'state/present_antenna_joint_positions')
            if (not isinstance(home, list) or len(home) != 2
                    or any(type(angle) not in (int, float) or not math.isfinite(angle) for angle in home)):
                raise ValueError('Mini 触角位置无效')
            offset = IDLE_ANTENNA_STEP
            # Keep interrupted pulses from accumulating toward a joint limit.
            lifted = [angle + (offset if angle < -offset / 2 else -offset) for angle in home]
            for target in (lifted, home):
                if self.cancel.is_set() or not allowed() or await self.request('GET', 'move/running'):
                    return
                if self.cancel.is_set() or not allowed():
                    return
                self.uncertain = True
                result = await self.request('POST', 'move/goto',
                                            {'antennas': target, 'duration': IDLE_ANTENNA_SECONDS})
                self.uuid, self.uncertain = result['uuid'], False
                self.controller.emit('mini_idle_accepted', body='reachy', move_uuid=self.uuid)
                await self.sleep(IDLE_ANTENNA_SECONDS + .10)
                running = await self.request('GET', 'move/running')
                if not any(item['uuid'] == self.uuid for item in running):
                    self.uuid = None
                if self.uuid:
                    return
        except Exception as exc:
            self.controller.emit('mini_idle_skipped', body='reachy', reason=type(exc).__name__)
        finally:
            self.status = 'completed'
            await self._cleanup_owned_move()

    async def _call_gesture(self, body, preset, allowed):
        try:
            if allowed():
                if body == 'reachy':
                    await self._move(preset, 'agent', allowed=allowed)
                elif self._is_preview('go2'):
                    self.controller.emit('go2_motion_preview', preset=preset, actor='agent')
                else:
                    pubsub = self._go2_pubsub()
                    standing = await self._go2_standing()
                    if allowed() and not self.cancel.is_set():
                        if preset in GO2_POSES or preset in GO2_POSE_KEYFRAMES:
                            await self._play_go2_pose(pubsub, standing, preset, 'agent')
                            if not self.cancel.is_set():
                                await self._settle_go2_pose(pubsub, preset, reference=standing)
                        elif preset in GO2_STANCES:
                            await self._play_go2_stance(pubsub, standing, preset, 'agent')
                            if not self.cancel.is_set():
                                await self._settle_go2_pose(pubsub, preset, reference=standing)
                        elif preset in GO2_MOVE_STEPS:
                            await self._play_go2_move_step(pubsub, standing, preset, 'agent')
                            if not self.cancel.is_set():
                                await self._settle_go2_pose(pubsub, preset, reference=standing)
                        else:
                            await self._go2_move_in_sequence(pubsub, standing, preset, 'agent', allowed=allowed)
            self.status = 'awaiting_observation' if self.go2_waiting else 'completed'
        except Exception as exc:
            self.status = 'fault'
            self.error = str(exc) if isinstance(exc, ValueError) else '通话动作未完成，请检查连接或站姿'
            self.controller.emit('call_gesture_failed', body=body, preset=preset, reason=self.error)
        finally:
            await self._cleanup_owned_move()

    async def _mini_ready(self):
        running = await self.request('GET', 'move/running')
        if self.cancel.is_set():
            return False
        if running:
            raise ValueError('Mini 正在执行其他程序的动作，请先结束该动作')
        health = await self.request('GET', 'daemon/status')
        if self.cancel.is_set():
            return False
        if health.get('state') != 'running' or health.get('error'):
            raise ValueError('Mini 实机服务未就绪')
        if health.get('simulation_enabled') or health.get('mockup_sim_enabled'):
            # A simulated daemon accepts moves that never reach the robot.
            raise ValueError('Mini 控制服务处于模拟模式，实机不会动；请在 Reachy Mini Control 中连接真机')
        return True

    async def _move(self, preset, actor='operator', *, allowed=None):
        if actor == 'agent':
            self.require_mini_featured(preset)
        if self._is_preview('reachy'):
            self.controller.emit('motion_preview_started', preset=preset, actor=actor)
            await self.sleep(PRESETS[preset][2])
            return
        if not await self._mini_ready():
            return
        if allowed is not None and not allowed():
            return
        if actor == 'agent':
            self.require_mini_featured(preset)
        dataset = MINI_LIBRARIES[MINI_ACTIONS[preset]['library']]['dataset']
        self.uncertain = True
        result = await self.request('POST', 'move/play/recorded-move-dataset/' + dataset + '/' + preset, {})
        self.uuid = result['uuid']
        self.uncertain = False
        self.controller.emit('motion_accepted', preset=preset, move_uuid=self.uuid, body='reachy', actor=actor)
        end = time.monotonic() + PRESETS[preset][2] + 12
        while not self.cancel.is_set():
            running = await self.request('GET', 'move/running')
            if not any(item['uuid'] == self.uuid for item in running):
                self.controller.emit('motion_task_ended', preset=preset, move_uuid=self.uuid,
                                     physical_completion='not_observed')
                self.uuid = None
                return
            if time.monotonic() > end:
                raise ValueError('动作任务超时，正在停止本次任务')
            await self.sleep(.15)

    async def _say(self, text):
        previous = self.controller.mode
        await self.controller.takeover()
        request = await self.controller.manual_reply(text)
        deadline = time.monotonic() + 100
        try:
            while not self.cancel.is_set():
                if self.controller.error:
                    raise ValueError(self.controller.error)
                snapshot = self.controller.snapshot()
                audio = snapshot['audio']
                if audio and audio['request_id'] == request:
                    turn = self.controller.memory.get(audio['turn_id'])
                    if turn.delivery in ('preview_completed', 'source_completed', 'estimated_completed', 'operator_confirmed'):
                        await self.sleep(.5)
                        return
                if time.monotonic() > deadline:
                    raise ValueError('固定语音超时，请停止后检查')
                await self.sleep(.15)
        finally:
            if previous == 'model_auto':
                await self.controller.resume()
            elif self.cancel.is_set():
                await self.controller.stop()

    def _go2_pubsub(self):
        self.require_go2_link()
        adapter=self.controller.bodies.adapters.get('go2')
        if not adapter or not adapter.ready():
            raise ValueError('Go2 未连接')
        transport=getattr(adapter,'transport',None)
        if transport is None or getattr(transport,'conn',None) is None:
            raise ValueError('Go2 动作链路未连接')
        return transport.conn.datachannel.pub_sub

    @asynccontextmanager
    async def _watch_go2(self, pubsub, receive):
        # The driver has one callback slot per topic. Readiness and motion must share it.
        async with self.go2_telemetry_lock:
            topic = 'rt/lf/sportmodestate'
            previous = pubsub.subscriptions.get(topic)

            def on_sample(message):
                if previous:
                    previous(message)
                data = message.get('data') if isinstance(message, dict) else None
                if isinstance(data, dict):
                    receive(data)

            if previous:
                pubsub.subscriptions[topic] = on_sample
            else:
                pubsub.subscribe(topic, on_sample)
            try:
                yield
            finally:
                if previous:
                    pubsub.subscriptions[topic] = previous
                else:
                    try:
                        pubsub.unsubscribe(topic)
                    finally:
                        pubsub.subscriptions.pop(topic, None)

    @staticmethod
    def _go2_roll(data):
        imu = data.get('imu_state')
        angles = imu.get('rpy') if isinstance(imu, dict) else None
        if isinstance(angles, list) and len(angles) == 3:
            roll = angles[0]
            if type(roll) in (int, float) and math.isfinite(roll):
                return roll
        return None

    @staticmethod
    def _go2_sample(data):
        height, velocity, yaw = data.get('body_height'), data.get('velocity'), data.get('yaw_speed')
        if not isinstance(velocity, list) or len(velocity) != 3:
            return None
        if not all(type(value) in (int, float) and math.isfinite(value) for value in [height, yaw, *velocity]):
            return None
        imu = data.get('imu_state')
        angles = imu.get('rpy') if isinstance(imu, dict) else None
        if not (isinstance(angles, list) and len(angles) == 3 and
                all(type(v) in (int, float) and math.isfinite(v) for v in angles)):
            angles = None
        return {'body_height': height, 'velocity': velocity, 'yaw_speed': yaw,
                'roll': MotionRunner._go2_roll(data), 'rpy': angles,
                'stamp': data.get('stamp'), 'mode': data.get('mode'), 'error_code': data.get('error_code')}

    @staticmethod
    def _go2_is_standing(sample):
        return (.2 <= sample['body_height'] <= .5 and max(map(abs, sample['velocity'])) <= .08
                and abs(sample['yaw_speed']) <= .1)

    async def _go2_standing(self):
        # A readiness check holds the server's operation lock. Don't make it wait
        # behind a running sequence, since the stop command needs that same lock.
        if self.go2_telemetry_lock.locked():
            raise ValueError('Go2 正在通过遥测判断当前动作，请等片段结束后再检查')
        received=asyncio.Event()
        sample = None

        def receive(data):
            nonlocal sample
            sample = self._go2_sample(data)
            received.set()

        async with self._watch_go2(self._go2_pubsub(), receive):
            await asyncio.wait_for(received.wait(), 4)
        if sample is None or not self._go2_is_standing(sample):
            raise ValueError('Go2 当前站立或静止读数不满足测试条件；未发送动作')
        return sample

    async def _go2_move(self, preset='stretch', actor='operator', *, continue_sequence=False):
        pose = preset in GO2_POSES or preset in GO2_POSE_KEYFRAMES
        stance = preset in GO2_STANCES
        move_step = preset in GO2_MOVE_STEPS
        if pose and continue_sequence:
            raise ValueError('原地姿态组合请独立执行或由实时通话 Agent 选择')
        if self._is_preview('go2'):
            self.controller.emit('go2_motion_preview', preset=preset, actor=actor)
            return
        self.preflight_preset('go2', preset)
        standing=await self._go2_standing()
        if self.cancel.is_set() or (not self.go2_armed and not self.auto_permit):
            return
        pubsub = self._go2_pubsub()
        if pose:
            await self._play_go2_pose(pubsub, standing, preset, actor)
            if self.auto_permit and not self.cancel.is_set():
                await self._settle_go2_pose(pubsub, preset, actor=actor, reference=standing)
        elif stance:
            await self._play_go2_stance(pubsub, standing, preset, actor)
            if (continue_sequence or self.auto_permit) and not self.cancel.is_set():
                await self._settle_go2_pose(pubsub, preset, actor=actor, reference=standing)
        elif move_step:
            await self._play_go2_move_step(pubsub, standing, preset, actor)
            if (continue_sequence or self.auto_permit) and not self.cancel.is_set():
                await self._settle_go2_pose(pubsub, preset, actor=actor, reference=standing)
        elif continue_sequence or self.auto_permit:
            await self._go2_move_in_sequence(
                pubsub, standing, preset, actor,
                allowed=(lambda: not self.cancel.is_set()) if self.auto_permit and not continue_sequence else None)
        else:
            await self._send_go2(pubsub, standing, preset, actor)

    async def _play_go2_pose(self, pubsub, standing, preset, actor):
        if preset == 'sway' and standing.get('roll') is None:
            raise ValueError('Go2 未读到侧倾角，无法执行左右摆身')
        self.go2_waiting = True
        self.go2_last_preset = preset
        self.go2_ack = None
        self.armed = self.go2_armed = False
        self.controller.emit('go2_pose_started', preset=preset, actor=actor, standing=standing)
        if preset == 'sway':
            self.go2_ack = await self._go2_sway(pubsub, standing['roll'])
        elif preset in GO2_POSE_KEYFRAMES:
            self.go2_ack = await self._go2_keyframe_preset(pubsub, standing, preset)
        else:
            self.go2_ack = await play_pose(pubsub, preset, self.cancel, self.sleep)
        if self.go2_ack is not None:
            self.controller.emit('go2_pose_returned', preset=preset, actor=actor,
                                 physical_completion='awaiting_operator')

    async def _go2_keyframe_preset(self, pubsub, standing, preset):
        baseline = standing.get('roll')
        exceeded = False

        def receive(data):
            nonlocal exceeded
            roll = self._go2_roll(data)
            if roll is not None and baseline is not None and abs(roll - baseline) > GO2_ROLL_GUARD:
                exceeded = True

        def check_pose():
            if exceeded:
                raise ValueError('Go2 侧倾超出安全范围，已尝试回中，请确认站稳')

        targets = [({'x': round(math.radians(frame.get('roll', 0.0)) * GO2_SIGNS['roll'], 4),
                     'y': round(math.radians(frame.get('pitch', 0.0)) * GO2_SIGNS['pitch'], 4),
                     'z': round(math.radians(frame.get('yaw', 0.0)) * GO2_SIGNS['yaw'], 4)}, frame['seconds'])
                   for frame in GO2_POSE_KEYFRAMES[preset]]
        targets.append(({'x': 0.0, 'y': 0.0, 'z': 0.0}, STUDIO_REST_SECONDS))
        async with self._watch_go2(pubsub, receive):
            return await play_keyframes(pubsub, targets, self.cancel, self.sleep, check_pose)

    async def _play_go2_stance(self, pubsub, standing, preset, actor):
        spec = GO2_STANCES[preset]
        self.go2_waiting = True
        self.go2_last_preset = preset
        self.go2_ack = None
        self.armed = self.go2_armed = False
        self.controller.emit('go2_motion_sent', preset=preset, api_id=spec['enter'],
                             recover_api_id=spec['recover'], send_count=1, standing=standing, actor=actor)
        self.go2_ack = await play_stance(
            pubsub, spec['enter'], spec['recover'], spec['hold_seconds'], self.cancel, self.sleep)
        if self.go2_ack is not None:
            self.controller.emit('go2_motion_reply', preset=preset, ack=self.go2_ack,
                                 physical_completion='awaiting_operator')

    async def _play_go2_move_step(self, pubsub, standing, preset, actor):
        spec = GO2_MOVE_STEPS[preset]
        self.go2_waiting = True
        self.go2_last_preset = preset
        self.go2_ack = None
        self.armed = self.go2_armed = False
        loop = asyncio.get_running_loop()
        last_seen = loop.time()

        def receive(data):
            nonlocal last_seen
            if self._go2_sample(data) is not None:
                last_seen = loop.time()

        def check_fresh():
            if loop.time() - last_seen > 0.75:
                raise ValueError('Go2 遥测中断，微步位移已紧急停止')

        self.controller.emit('go2_motion_sent', preset=preset, api_id=1008,
                             velocity=[spec['vx'], spec['vy'], spec['vyaw']],
                             seconds=spec['seconds'], standing=standing, actor=actor)
        async with self._watch_go2(pubsub, receive):
            self.go2_ack = await play_move_step(
                pubsub, spec['vx'], spec['vy'], spec['vyaw'], spec['seconds'],
                self.cancel, self.sleep, check_fresh)
        if self.go2_ack is not None:
            self.controller.emit('go2_motion_reply', preset=preset, ack=self.go2_ack,
                                 physical_completion='awaiting_operator')

    async def _settle_go2_pose(self, pubsub, preset, actor='agent', *, reference=None):
        """Only fresh, neutral standing telemetry can release the next call gesture."""
        loop = asyncio.get_running_loop()
        stable_since = last_stable = None
        device_error = None
        pending_status = None
        last_sample = None
        last_device_stamp = None

        def receive(data):
            nonlocal stable_since, last_stable, device_error, pending_status, last_sample, last_device_stamp
            error = data.get('error_code')
            if error == 1091 and (preset == 'custom' or (reference and reference.get('error_code') == 1091)):
                pending_status = error
            elif type(error) is int and error != 0:
                device_error = error
            sample = self._go2_sample(data)
            if sample:
                last_sample = sample
            imu = data.get('imu_state')
            angles = imu.get('rpy') if isinstance(imu, dict) else None
            neutral = False
            if sample and sample['rpy'] is not None:
                roll, pitch, heading = angles
                base = reference.get('rpy') if reference else None
                if base is not None or reference is None:
                    heading_error = 0.0 if preset in GO2_MOVE_STEPS else math.remainder(
                        heading - (base[2] if base else 0), math.tau)
                    neutral = max(abs(roll), abs(pitch), abs(heading_error)) < .08
                    if base:
                        neutral = (max(abs(roll), abs(pitch)) < .15 and
                                   max(abs(roll-base[0]), abs(pitch-base[1]), abs(heading_error)) < .08)
            # The site's Go2 reports the pose marker even at rest. Match it to
            # this clip's starting mode and require advancing device timestamps.
            status_ok = type(error) is int and error == 0
            if reference and error == 1091 and reference.get('error_code') == error and sample:
                mode = sample.get('mode')
                stamp = sample.get('stamp')
                initial = reference.get('stamp')
                if mode in (0, 1, 2) and mode == reference.get('mode') and isinstance(stamp, dict) and isinstance(initial, dict):
                    tick = (stamp.get('sec'), stamp.get('nanosec'))
                    start = (initial.get('sec'), initial.get('nanosec'))
                    if all(type(v) is int for v in (*start, *tick)) and tick > (last_device_stamp or start):
                        last_device_stamp = tick
                        status_ok = True
            if not status_ok or not sample or not neutral or not self._go2_is_standing(sample):
                stable_since = last_stable = None
                return
            now = loop.time()
            if last_stable is None or now - last_stable > GO2_SAMPLE_MAX_GAP:
                stable_since = now
            last_stable = now

        async with self._watch_go2(pubsub, receive):
            deadline = loop.time() + GO2_SETTLE_TIMEOUT
            while not self.cancel.is_set() and loop.time() < deadline:
                if device_error is not None:
                    raise ValueError(f'Go2 遥测报告设备状态（{device_error}），请现场确认站稳')
                if (last_stable is not None and last_stable - stable_since >= GO2_SETTLE_SECONDS
                        and loop.time() - last_stable <= GO2_SAMPLE_MAX_GAP):
                    self.controller._allowed()
                    if self.controller.body != 'go2' or self._go2_pubsub() is not pubsub:
                        raise ValueError('Go2 身体或连接已改变，请确认站稳')
                    self.go2_waiting = False
                    self.controller.emit('go2_sequence_settled', preset=preset, actor=actor,
                                         physical_completion='telemetry_estimated', sample=last_sample,
                                         previous_status=pending_status)
                    return
                await self.sleep(.05)
        if not self.cancel.is_set():
            self.controller.emit('go2_settle_timeout', preset=preset, sample=last_sample,
                                 previous_status=pending_status)
            if pending_status is not None:
                raise ValueError(f'Go2 设备状态（{pending_status}）后未检测到稳定恢复，请现场核对')
            raise ValueError('Go2 回中或站稳状态未确认，请现场核对')

    async def _go2_sway(self, pubsub, baseline):
        exceeded_limit = False

        def receive(data):
            nonlocal exceeded_limit
            roll = self._go2_roll(data)
            if roll is not None and abs(roll - baseline) > .22:
                exceeded_limit = True

        def check_pose():
            if exceeded_limit:
                raise ValueError('Go2 侧倾超过约 12.6°，已尝试回中，请确认站稳')

        async with self._watch_go2(pubsub, receive):
            return await play_pose(pubsub, 'sway', self.cancel, self.sleep, check_pose)

    async def _send_go2(self, pubsub, standing, preset, actor, *, on_dispatch=None, allowed=None):
        # The RPC can reply after the gesture has run. Shield its future: cancelling it
        # on an early timeout made the driver's late response raise InvalidStateError.
        self.go2_ack=None
        api_id=GO2_PRESETS[preset]['api_id']
        async def publish():
            if self.cancel.is_set() or allowed is not None and not allowed():
                raise ValueError('动作已取消或本轮播放已结束')
            self.go2_waiting = True
            self.go2_last_preset = preset
            self.armed = self.go2_armed = False
            self.controller.emit('go2_motion_sent', preset=preset, api_id=api_id, send_count=1, standing=standing, actor=actor)
            if on_dispatch is not None:
                on_dispatch()
            return await pubsub.publish_request_new('rt/api/sport/request', {'api_id': api_id, 'parameter': '{}'})

        request=asyncio.create_task(publish())
        request.add_done_callback(lambda task: task.exception() if not task.cancelled() else None)
        try:
            reply=await asyncio.wait_for(asyncio.shield(request),GO2_REPLY_TIMEOUT)
            status=reply.get('data',{}).get('header',{}).get('status',{})
            self.go2_ack=status if isinstance(status, dict) else {}
        except asyncio.TimeoutError:
            self.go2_ack={'code':'unknown_timeout_no_retry'}
        self.controller.emit('go2_motion_reply',preset=preset,ack=self.go2_ack,
                             physical_completion='awaiting_telemetry' if on_dispatch is not None else 'awaiting_operator')

    async def _go2_move_in_sequence(self, pubsub, standing, preset, actor, *, allowed=None):
        session = self.controller.memory.session_id
        mini_armed = self.armed
        dispatched = moved = acknowledged = False
        stable_since = last_stable = None
        device_error = None
        loop = asyncio.get_running_loop()

        def on_dispatch():
            nonlocal dispatched
            dispatched = True

        def receive(data):
            nonlocal moved, stable_since, last_stable, device_error
            if not dispatched:
                return
            error = data.get('error_code', 0)
            if type(error) is int and error != 0:
                device_error = error
            sample = self._go2_sample(data)
            # A request reply is not a completion event. Look for movement, then fresh stable readings.
            if sample is None or type(error) is not int or error != 0:
                stable_since = last_stable = None
                return
            feet = data.get('foot_speed_body')
            feet_moving = (isinstance(feet, list) and len(feet) == 12
                           and all(type(speed) in (int, float) and math.isfinite(speed) for speed in feet)
                           and max(map(abs, feet)) > GO2_FOOT_SPEED_LIMIT)
            near_start = abs(sample['body_height'] - standing['body_height']) <= GO2_HEIGHT_TOLERANCE
            active = not near_start or feet_moving or not self._go2_is_standing(sample)
            moved = moved or active
            stationary = not active and data.get('mode', 0) in (0, 1)
            if not stationary or not moved or not acknowledged:
                stable_since = last_stable = None
                return
            now = loop.time()
            if last_stable is None or now - last_stable > GO2_SAMPLE_MAX_GAP:
                stable_since = now
            last_stable = now

        async with self._watch_go2(pubsub, receive):
            if self.cancel.is_set():
                return
            if allowed is None:
                self.preflight_preset('go2', preset)
            elif not allowed():
                return
            if self.controller.body != 'go2' or self.controller.memory.session_id != session:
                raise ValueError('身体或场次已改变，未发送 Go2 动作')
            await self._send_go2(pubsub, standing, preset, actor, on_dispatch=on_dispatch, allowed=allowed)
            if self.cancel.is_set():
                return
            code = self.go2_ack.get('code')
            if type(code) is not int or code != 0:
                raise ValueError('未收到 Go2 成功回执，后续步骤已取消')
            acknowledged = True
            deadline = loop.time() + GO2_SETTLE_TIMEOUT
            while not self.cancel.is_set() and loop.time() < deadline:
                if device_error is not None:
                    raise ValueError(f'Go2 遥测报告设备故障（{device_error}），后续步骤已取消')
                if (last_stable is not None and last_stable - stable_since >= GO2_SETTLE_SECONDS
                        and loop.time() - last_stable <= GO2_SAMPLE_MAX_GAP):
                    self.controller._allowed()
                    if (self.controller.body != 'go2' or self.controller.memory.session_id != session
                            or self._go2_pubsub() is not pubsub):
                        raise ValueError('Go2 连接、身体或场次已改变，后续步骤已取消')
                    self.controller.emit('go2_sequence_settled', preset=preset, actor=actor,
                                         physical_completion='telemetry_estimated')
                    self.go2_waiting = False
                    self.armed = mini_armed
                    return
                await self.sleep(.05)
        if not self.cancel.is_set():
            raise ValueError('Go2 动作或站稳状态未能从遥测确认，后续步骤已取消')

    async def follow_reply(self, request_id, preset, *, actor='dialogue', revoke_unused_go2_grant=False):
        """Attach only to this actual reply; never generate replacement dialogue."""
        async with self.lock:
            if self.task and not self.task.done():
                raise ValueError('动作仍在运行')
            if self.enforce_control:
                self.require_control(actor)
            self.preflight_preset(self.controller.body,preset)
            self.cancel=asyncio.Event()
            self.kind='dialogue'
            self.status,self.error='running',None
            self.task = asyncio.create_task(self._follow_reply(
                request_id, preset, self.controller.body, self.controller.epoch, self.controller.memory.session_id,
                actor=actor, revoke_unused_go2_grant=revoke_unused_go2_grant))

    async def _follow_reply(self, request_id, preset, body, epoch, session, *, actor='dialogue',
                            revoke_unused_go2_grant=False):
        try:
            deadline=time.monotonic()+120
            self.controller.emit('dialogue_motion_waiting',request_id=request_id,preset=preset,body=body)
            while not self.cancel.is_set():
                if (self.controller.request_id!=request_id or self.controller.body!=body
                    or self.controller.epoch!=epoch or self.controller.memory.session_id!=session):
                    self.cancel.set()
                    break
                if self.controller.error:
                    raise ValueError('回复未能播放，本轮动作未触发')
                audio=self.controller.audio
                if audio and audio['request_id']==request_id:
                    delivery=self.controller.memory.get(audio['turn_id']).delivery
                    if delivery=='playing':
                        self.preflight_preset(body,preset)
                        self.controller.emit('dialogue_motion_started',request_id=request_id,preset=preset,body=body)
                        if body=='reachy':
                            await self._move(preset, actor)
                        else:
                            await self._go2_move(preset, actor)
                        break
                    if delivery in ('cancelled','interrupted','failed','source_completed','preview_completed','estimated_completed'):
                        raise ValueError('未捕获本轮语音播放窗口，本轮不补发动作')
                if time.monotonic()>deadline:
                    raise ValueError('等待真实回复超时，本轮不发送动作')
                await self.sleep(.02)
            self.status='awaiting_observation' if self.go2_waiting else ('stopped' if self.cancel.is_set() else 'completed')
        except Exception as exc:
            self.status='fault'
            self.error=str(exc) if isinstance(exc,ValueError) else '对话联动未完成，请检查连接及回复状态'
        finally:
            if revoke_unused_go2_grant:
                self.go2_armed = False
            await self._cleanup_owned_move()

    async def _cleanup_owned_move(self):
        move_id = self.uuid
        if not move_id:
            return
        try:
            await self.request('POST', 'move/stop', {'uuid': move_id})
        except Exception:
            # The daemon can remove a finished move just before it receives stop.
            running = None
            with suppress(Exception):
                running = await self.request('GET', 'move/running')
            if not (isinstance(running, list)
                    and all(isinstance(move, dict) and isinstance(move.get('uuid'), str) for move in running)
                    and all(move['uuid'] != move_id for move in running)):
                self.uncertain = True
                self.status, self.error = 'fault', 'Mini 停止未确认，请现场检查'
                self.controller.emit('mini_move_stop_unconfirmed', body='reachy', move_uuid=move_id)
                return
            self.controller.emit('mini_move_already_ended', body='reachy', move_uuid=move_id)
        self.uuid = None

    async def confirm_go2(self):
        if self.task and not self.task.done():
            raise ValueError('请等待当前请求结束')
        if not self.go2_waiting:
            raise ValueError('没有待确认的 Go2 动作')
        standing=await self._go2_standing()
        self.controller.emit('go2_motion_observed',preset=self.go2_last_preset,physical_completion='operator_confirmed',standing=standing)
        self.go2_waiting=False
        self.error=None
        self.status='stopped' if self.kind == 'sequence' else 'completed'

    async def _move_say(self, step, actor='operator', *, continue_sequence=False):
        speech=asyncio.create_task(self._say(step['text']))
        try:
            end=time.monotonic()+80
            while True:
                audio=self.controller.audio
                if (self.controller.state=='speaking' and audio
                    and self.controller.memory.get(audio['turn_id']).delivery=='playing'):
                    break
                if self.cancel.is_set():
                    return
                if speech.done():
                    await speech
                    raise ValueError('未观察到语音开始，未发送动作')
                if time.monotonic()>end:
                    raise ValueError('语音等待超时，未发送动作')
                await self.sleep(.05)
            if self.cancel.is_set():
                return
            if step['body']=='reachy':
                await self._move(step['preset'], actor)
            else:
                await self._go2_move(step['preset'], actor, continue_sequence=continue_sequence)
            await speech
        finally:
            if not speech.done():
                speech.cancel()
                await asyncio.gather(speech,return_exceptions=True)
                await self.controller.stop()

    async def clear_go2_unobserved(self):
        if self.task and not self.task.done():
            raise ValueError('当前片段仍在执行')
        if not self.go2_waiting:
            raise ValueError('没有待观察的 Go2 动作')
        standing=await self._go2_standing()
        self.controller.emit('go2_motion_unobserved',preset=self.go2_last_preset,standing_now=standing,
                             physical_completion='not_observed')
        self.go2_waiting=False
        self.go2_armed=False
        self.armed=False
        self.status='idle'
        self.error=None

    async def _run(self, steps, session, needs_arm=False, *, actor='operator', continue_sequence=False,
                   revoke_unused_go2_grant=False):
        try:
            for index, step in enumerate(steps):
                if self.cancel.is_set():
                    break
                self.check(needs_arm)
                if self.controller.memory.session_id != session:
                    raise ValueError('场次已改变，取消旧片段')
                self.step = index + 1
                self.controller.emit('sequence_step', index=self.step, kind=step['type'])
                if step['type'] == 'move':
                    await self._move(step['preset'], actor)
                elif step['type'] == 'wait':
                    await self.sleep(step['seconds'])
                elif step['type'] == 'switch':
                    await self.controller.switch(step['body'], False)
                elif step['type'] == 'say':
                    await self._say(step['text'])
                elif step['type'] == 'go2_move':
                    await self._go2_move(step['preset'], actor, continue_sequence=continue_sequence)
                elif step['type']=='move_say':
                    await self._move_say(step, actor, continue_sequence=continue_sequence)
            self.status = 'awaiting_observation' if self.go2_waiting else ('stopped' if self.cancel.is_set() else 'completed')
        except Exception as exc:
            self.status='fault'
            self.error=str(exc) if isinstance(exc,ValueError) else '片段未完成，请核对当前身体、连接与运行任务'
        finally:
            if revoke_unused_go2_grant:
                self.go2_armed = False
            await self._cleanup_owned_move()
            self.step = None

    # ---------- studio: one participant-designed expression on the current robot body ----------
    async def start_studio(self, body, plan, run_id, on_done, play_sound):
        """Run one body's studio timeline on the robot. The research team has confirmed the scene;
        every Go2 step still starts from a standing check and needs settled telemetry to continue."""
        async with self.lock:
            if self.task and not self.task.done():
                raise ValueError('上一段动作还在执行，请等它结束或先停止')
            if self.enforce_control:
                self.require_control('operator')
            moving = [clip for clip in plan['clips'] if clip['kind'] != 'pause']
            self.check(body == 'reachy' and bool(moving))
            if self.controller.body != body:
                raise ValueError('身体已改变，请重新选择')
            if body == 'go2' and moving and not self._is_preview('go2'):
                self.require_go2_link()
            self.cancel = asyncio.Event()
            self.kind, self.status, self.error = 'studio', 'running', None
            self.task = asyncio.create_task(self._run_studio(
                body, plan, run_id, on_done, play_sound, self.controller.memory.session_id))

    def _studio_check(self, body, session, needs_arm):
        """Between clips. Conversation keeps going (new inputs change the voice epoch), so only a
        body change, a paused or ended session, or a lost permission stops the expression."""
        c = self.controller
        if c.memory.session_id != session or c.body != body:
            raise ValueError('身体或场次已改变，后续片段已取消')
        if c.log_error or c.state in {'idle', 'paused', 'fault', 'ended'}:
            raise ValueError('场次已暂停或需要处理，后续片段已取消')
        if self.uncertain:
            raise ValueError('前一次指令结果未知，请先核对 Mini 运行任务')
        if self.go2_waiting:
            raise ValueError('Go2 上一个动作还未确认站稳，后续片段已取消')
        if needs_arm and not self._is_preview('reachy') and not self.armed and not self.auto_permit:
            raise ValueError('Mini 实机动作许可已收回，后续片段已取消')

    async def _studio_sounds(self, body, sounds, run_id, play_sound, started):
        for sound in sounds:
            delay = started + sound['at'] - time.monotonic()
            if delay > 0:
                await self.sleep(delay)
            if self.cancel.is_set():
                return
            await play_sound(body, sound['sound'], run_id)

    async def _run_studio(self, body, plan, run_id, on_done, play_sound, session):
        started = time.monotonic()
        sounds = asyncio.create_task(self._studio_sounds(body, plan['sounds'], run_id, play_sound, started))
        status, error = 'completed', None
        try:
            for index, clip in enumerate(plan['clips']):
                if self.cancel.is_set():
                    break
                self._studio_check(body, session, body == 'reachy' and clip['kind'] != 'pause')
                self.step = index + 1
                self.controller.emit('studio_clip_started', run_id=run_id, index=self.step, kind=clip['kind'],
                                     target_body=body, preset=clip.get('preset'), name=clip.get('name'))
                if clip['kind'] == 'pause':
                    await self.sleep(clip['seconds'])
                elif clip['kind'] == 'gesture':
                    for _ in range(clip['repeat']):
                        if self.cancel.is_set():
                            break
                        if body == 'reachy':
                            await self._move(clip['preset'])
                        else:
                            await self._go2_studio_gesture(clip['preset'])
                elif body == 'reachy':
                    await self._mini_pose(clip)
                else:
                    await self._go2_custom_pose(clip)
            if not self.cancel.is_set():
                await sounds  # sounds may be scheduled after the last movement
            status = 'stopped' if self.cancel.is_set() else 'completed'
            self.status = 'awaiting_observation' if self.go2_waiting else status
        except Exception as exc:
            status = 'fault'
            self.status = 'fault'
            self.error = error = str(exc) if isinstance(exc, ValueError) else '表达未执行完，请核对身体、连接与运行任务'
        finally:
            if not sounds.done():
                sounds.cancel()
            await asyncio.gather(sounds, return_exceptions=True)
            await self._cleanup_owned_move()
            self.step = None
            with suppress(Exception):
                on_done(run_id, status, error)

    def _studio_frames(self, clip, limits=None):
        """Keyframes scaled by the clip's amplitude and speed, plus an optional return to rest."""
        frames = []
        for frame in clip['frames']:
            pose = {key: value * clip['amplitude'] for key, value in frame.items() if key != 'seconds'}
            frames.append((pose, max(.1, frame['seconds'] / clip['speed'])))
        if clip.get('return_to_rest', True):
            frames.append(({key: 0.0 for key in frames[0][0]}, STUDIO_REST_SECONDS))
        return frames

    async def _await_mini_move(self, seconds):
        end = time.monotonic() + seconds + 6
        while not self.cancel.is_set():
            running = await self.request('GET', 'move/running')
            if not any(item.get('uuid') == self.uuid for item in running):
                self.uuid = None
                return
            if time.monotonic() > end:
                raise ValueError('Mini 姿态任务超时，正在停止')
            await self.sleep(.1)

    async def _mini_pose(self, clip):
        frames = self._studio_frames(clip)
        if self._is_preview('reachy'):
            self.controller.emit('studio_pose_preview', target_body='reachy', frames=len(frames))
            await self.sleep(sum(seconds for _, seconds in frames))
            return
        if not await self._mini_ready():
            return
        for pose, seconds in frames:
            if self.cancel.is_set():
                return
            rad = {key: math.radians(pose.get(key, 0.0)) * MINI_SIGNS[key] for key in MINI_SIGNS}
            body = {'head_pose': {'x': 0.0, 'y': 0.0, 'z': 0.0,
                                  'roll': round(rad['roll'], 4), 'pitch': round(rad['pitch'], 4),
                                  'yaw': round(rad['yaw'], 4)},
                    'antennas': [round(rad[side], 4) for side in MINI_ANTENNA_ORDER],
                    'body_yaw': round(rad['body_yaw'], 4), 'duration': round(seconds, 2),
                    'interpolation': 'minjerk'}
            self.uncertain = True
            result = await self.request('POST', 'move/goto', body)
            self.uuid, self.uncertain = result['uuid'], False
            self.controller.emit('studio_pose_accepted', target_body='reachy', move_uuid=self.uuid,
                                 seconds=round(seconds, 2))
            await self._await_mini_move(seconds)

    async def _go2_studio_gesture(self, preset):
        if self._is_preview('go2'):
            self.controller.emit('go2_motion_preview', preset=preset, actor='operator')
            return
        pubsub = self._go2_pubsub()
        standing = await self._go2_standing()
        if self.cancel.is_set():
            return
        mini_armed = self.armed
        try:
            if preset in GO2_POSES or preset in GO2_POSE_KEYFRAMES:
                await self._play_go2_pose(pubsub, standing, preset, 'operator')
                if not self.cancel.is_set():
                    await self._settle_go2_pose(pubsub, preset, actor='operator', reference=standing)
            elif preset in GO2_STANCES:
                await self._play_go2_stance(pubsub, standing, preset, 'operator')
                if not self.cancel.is_set():
                    await self._settle_go2_pose(pubsub, preset, actor='operator', reference=standing)
            elif preset in GO2_MOVE_STEPS:
                if not self.go2_move_allowed:
                    raise ValueError('微步移动需先确认场地空旷并打开「允许 Go2 微步位移」开关')
                await self._play_go2_move_step(pubsub, standing, preset, 'operator')
                if not self.cancel.is_set():
                    await self._settle_go2_pose(pubsub, preset, actor='operator', reference=standing)
            else:
                await self._go2_move_in_sequence(pubsub, standing, preset, 'operator',
                                                 allowed=lambda: not self.cancel.is_set())
        finally:
            self.armed = mini_armed  # a Go2 step never changes the Mini permission

    async def _go2_custom_pose(self, clip):
        frames = self._studio_frames(clip)
        if self._is_preview('go2'):
            self.controller.emit('studio_pose_preview', target_body='go2', frames=len(frames))
            await self.sleep(sum(seconds for _, seconds in frames))
            return
        pubsub = self._go2_pubsub()
        standing = await self._go2_standing()
        if self.cancel.is_set():
            return
        baseline = standing.get('roll')
        exceeded = False

        def receive(data):
            nonlocal exceeded
            roll = self._go2_roll(data)
            if roll is not None and baseline is not None and abs(roll - baseline) > GO2_ROLL_GUARD:
                exceeded = True

        def check_pose():
            if exceeded:
                raise ValueError('Go2 侧倾超出安全范围，已尝试回中，请确认站稳')

        targets = [({'x': round(math.radians(pose.get('roll', 0.0)) * GO2_SIGNS['roll'], 4),
                     'y': round(math.radians(pose.get('pitch', 0.0)) * GO2_SIGNS['pitch'], 4),
                     'z': round(math.radians(pose.get('yaw', 0.0)) * GO2_SIGNS['yaw'], 4)}, seconds)
                   for pose, seconds in frames]
        mini_armed = self.armed
        self.go2_waiting, self.go2_last_preset, self.go2_ack = True, 'custom', None
        self.controller.emit('go2_pose_started', preset='custom', actor='operator', standing=standing,
                             frames=len(targets))
        try:
            async with self._watch_go2(pubsub, receive):
                self.go2_ack = await play_keyframes(pubsub, targets, self.cancel, self.sleep, check_pose)
            if self.go2_ack is not None:
                self.controller.emit('go2_pose_returned', preset='custom', actor='operator',
                                     physical_completion='awaiting_telemetry', ack=self.go2_ack)
            if not self.cancel.is_set():
                await self._settle_go2_pose(pubsub, 'custom', actor='operator', reference=standing)
        finally:
            self.armed = mini_armed

    async def stop(self, disarm=False):
        async with self.lock:
            self.cancel.set()
            if self.task and not self.task.done():
                try:
                    await asyncio.wait_for(asyncio.shield(self.task), 15)
                except asyncio.TimeoutError:
                    self.uncertain = True
            if disarm:
                self.armed = False
                self.go2_armed = False
            if self.go2_waiting:
                raise ValueError('后续步骤已取消；Go2 内置动作须用遥控器处理并现场确认，不会重发')
            if self.uncertain:
                raise ValueError('Mini 动作或停止结果未知；先核对运行任务，不能继续切换')

    async def reconcile(self):
        if self.task and not self.task.done():
            raise ValueError('任务仍在执行，请先停止')
        if await self.request('GET', 'move/running'):
            raise ValueError('Mini 仍有运行任务，请在 Control 中检查，不会擅自停止其他任务')
        self.uncertain, self.uuid, self.error, self.status = False, None, None, 'idle'
