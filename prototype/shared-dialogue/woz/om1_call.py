"""OM1's observation → action calls → connector pattern for the shared realtime call.

Receive a gesture from the realtime model or the fallback planner and dispatch
it during the matching reply. Each permission belongs to one body and one call.
"""
import asyncio
import json
import random
import re
import time
import uuid

from .providers import ProviderError
from .response_actions import model_catalog

MINI_REQUEST = re.compile(
    r'^(?:你好[，,。 ]*)?(?:现在|这次)?(?:请你?|你?(?:能不能|能|可以))?'
    r'(?:一?边(?:回答|说话|说)一?边)?(?:给我|跟我|为我)?'
    r'(?P<gesture>点(?:一下|点)?头|歪(?:一下|一歪|歪)?头)'
    r'(?:向(?:左|右)|一下)?(?:吗|吧|好吗)?(?=[，,。！？.!?]|$)'
)
NO_MOVEMENT = re.compile(r'不要动|别动|保持不动|先不动|停止动作|别做动作|不要做动作|只用语音|只说话')
RESUME_MOVEMENT = re.compile(r'(?:现在)?(?:你)?(?:可以|能)(?:继续做动作|动了)[。！？.!?]*')
MINI_GESTURE_TOOL = 'schedule_mini_gesture'
STUDIO_EXPRESSION_TOOL = 'trigger_expression'
MINI_IDLE_INTERVAL = 4.0
BACKCHANNEL_SPEAK_SECONDS = 2.2
THINKING_CUE_SECONDS = 0.45
IDLE_PRESENCE_MIN = {'reachy': 8.0, 'go2': 14.0}
IDLE_PRESENCE_MAX = {'reachy': 14.0, 'go2': 22.0}
PROACTIVE_MAX_UNANSWERED = 1
_MOMENT_NAMES = {'listening': '倾听反馈', 'thinking': '思考微态', 'idle': '安静在场'}


def studio_expression_tool(eligible):
    meanings = '；'.join(f"{e['id']}（{e['name']}：{e['intent']}）" for e in eligible)
    return {
        'type': 'function',
        'function': {
            'name': STUDIO_EXPRESSION_TOOL,
            'description': (
                '在回复用户时，从当前身体可用的已编排表达方案中挑选最贴合此刻意图的一个方案伴随执行。'
                '仅当用户对话明显匹配某个方案的触发时刻时调用，普通闲聊无需每轮调用。'
                '用户要求安静、暂停或不要动时不要调用。每条用户发言最多调用一次。'
            ),
            'parameters': {
                'type': 'object',
                'properties': {'expression_id': {
                    'type': 'string',
                    'enum': [e['id'] for e in eligible],
                    'description': meanings,
                }},
                'required': ['expression_id'],
            },
        },
    }


def mini_gesture_tool(catalog):
    meanings = '；'.join(f"{g['id']}（{g['name']}：{g['meaning']}）" for g in catalog)
    return {
        'type': 'function',
        'function': {
            'name': MINI_GESTURE_TOOL,
            'description': (
                '为即将说出的这一句安排一个自然的伴随动作。新的用户发言可以再次调用。'
                '确认或回应用户用点头，好奇时可歪头，庆祝时可用开心。'
                '用户明确要求可用动作时优先安排。用户要求安静或不动时跳过。'
            ),
            'parameters': {
                'type': 'object',
                'properties': {'gesture': {
                    'type': 'string', 'enum': [g['id'] for g in catalog], 'description': meanings,
                }},
                'required': ['gesture'],
            },
        },
    }


class CallActionAgent:
    def __init__(self, live):
        self.live = live
        self.grants = set()
        self.item = None
        self.plan = None
        self.preset = None
        self.expression_id = None
        self.trigger_text = ''
        self.note = ''
        self.paused = False
        self.used_mini_tool = False
        self.next_idle = time.monotonic() + MINI_IDLE_INTERVAL
        self.last_activity_at = time.monotonic()
        self.user_speech_started_at = None
        self.backchannel_item = None
        self.thinking_item = None
        self.proactive_sent = 0
        self.next_presence_at = time.monotonic() + IDLE_PRESENCE_MIN['reachy']
        self.reset_turn()

    def note_activity(self, *, user_spoke=False):
        now = time.monotonic()
        self.last_activity_at = now
        body = self.live.body or 'reachy'
        low = IDLE_PRESENCE_MIN.get(body, 8.0)
        high = IDLE_PRESENCE_MAX.get(body, 14.0)
        self.next_presence_at = now + random.uniform(low, high)
        if user_spoke:
            self.proactive_sent = 0

    def note_user_speech_start(self, item):
        self.user_speech_started_at = time.monotonic()
        self.backchannel_item = None
        self.thinking_item = None
        self.note_activity(user_spoke=True)

    def note_user_speech_stop(self):
        self.user_speech_started_at = None
        self.last_activity_at = time.monotonic()

    def reset_turn(self, item=None, *, wait_for_transcript=False):
        if self.plan and not self.plan.done():
            self.plan.cancel()
        self.item, self.plan, self.preset = item, None, None
        self.expression_id = None
        self.trigger_text = ''
        self.preset_source = None
        self.turn_ready = not wait_for_transcript
        self.dispatched = False
        if wait_for_transcript:
            self.stop_idle()

    def revoke(self, body=None):
        if body is None:
            self.grants.clear()
        else:
            self.grants.discard(body)
        if body in (None, 'reachy'):
            self.paused = self.used_mini_tool = False
            self.stop_idle()
        elif body == self.live.body:
            self.paused = False
        if body is None or body == self.live.body:
            self.reset_turn()
            self.note = ''
            if self.live.motion_task and not self.live.motion_task.done():
                self.live.motion.cancel.set()

    def studio_agent_enabled(self):
        live = self.live
        studio = getattr(live, 'studio', None)
        return bool(
            live.motion_context_only and live._stream_allowed()
            and studio is not None and studio.agent_mode
            and not self.paused
        )

    def enabled(self):
        live = self.live
        return (live.motion is not None and live.motion_context_only and live._stream_allowed()
                and live.body in self.grants and live.motion.control == 'agent'
                and getattr(live.motion, 'agent_allowed', True)
                and not (live.body == 'reachy' and self.paused))

    def catalog(self, body):
        featured = self.live.motion.mini_featured if self.live.motion else None
        return model_catalog(body, featured)

    def stop_idle(self):
        self.next_idle = time.monotonic() + MINI_IDLE_INTERVAL
        motion = self.live.motion
        if motion and motion.kind == 'call_idle' and motion.task and not motion.task.done():
            motion.cancel.set()

    def _select(self, body, preset, source):
        self.preset, self.preset_source = preset, source
        self.note = next(('已选择' + g['name'] for g in self.catalog(body) if g['id'] == preset), '本轮仅语音')
        self.live.controller.emit('call_gesture_decided', body=body, preset=preset, actor='agent', source=source)
        if preset:
            self.stop_idle()

    def schedule_studio_expression(self, item, arguments):
        live = self.live
        if item != self.item or not self.studio_agent_enabled() or self.dispatched:
            return '当前未开启 Agent 自主表达或本轮已安排动作，请直接用语音回复。'
        try:
            args = json.loads(arguments)
        except (ValueError, TypeError):
            args = None
        if not isinstance(args, dict) or set(args) != {'expression_id'}:
            return '表达方案参数无效，请直接用语音回复。'
        expr_id = args['expression_id']
        if not isinstance(expr_id, str):
            return '表达方案编号无效，请直接用语音回复。'
        repertoire = live.studio.agent_catalog(live.body)
        matched = next((e for e in repertoire['eligible'] if e['id'] == expr_id), None)
        if matched is None:
            return '该表达方案当前身体不可用或已受安全策略限制，请直接用语音回复。'
        self.expression_id = expr_id
        self.preset_source = 'studio_tool'
        self.note = '已安排方案：' + matched['name']
        live.controller.emit('call_expression_decided', body=live.body, design_id=expr_id,
                             name=matched['name'], actor='agent', source='realtime_tool')
        self.stop_idle()
        return f"已为本轮回复安排表达方案「{matched['name']}」。收到下一条用户发言后可以重新判断。"

    def schedule_mini_gesture(self, item, arguments):
        if item != self.item or self.live.body != 'reachy' or not self.enabled() or self.dispatched:
            return '本轮动作未获许可。'
        try:
            args = json.loads(arguments)
        except (ValueError, TypeError):
            args = None
        catalog = {g['id'] for g in self.catalog('reachy')}
        if not isinstance(args, dict) or set(args) != {'gesture'}:
            return '动作参数无效。'
        preset = args['gesture']
        if not isinstance(preset, str) or preset not in catalog:
            return '该 Mini 动作未选中。'
        self.used_mini_tool = True
        if self.preset_source != 'explicit_request':
            self._select('reachy', preset, 'realtime_tool')
        return '已为本轮回复安排动作。收到下一条用户发言后可以重新选择动作。'

    def observe(self, item, transcript=''):
        if not item or item != self.item:
            return
        live = self.live
        body = live.body
        if transcript:
            self.trigger_text = transcript
        if transcript and (body == 'reachy' or self.studio_agent_enabled()):
            if NO_MOVEMENT.search(transcript):
                self.paused = True
                self.preset = None
                self.expression_id = None
                self.note = '按要求保持不动'
                self.stop_idle()
                if live.motion_task and not live.motion_task.done():
                    live.motion.cancel.set()
                return
            if RESUME_MOVEMENT.fullmatch(transcript):
                self.paused = False
                self.stop_idle()
                self.turn_ready = True
                return
            if body == 'reachy' and not getattr(live, 'studio_tool_enabled', False):
                request = MINI_REQUEST.match(transcript)
                if request:
                    self.paused = False
                    self.turn_ready = True
                    if self.enabled() and not self.dispatched:
                        preset = 'simple_nod' if request['gesture'].startswith('点') else 'head_tilt_roll'
                        if preset in live.motion.mini_featured:
                            self._select(body, preset, 'explicit_request')
                        else:
                            self.preset = None
                            self.note = '请求的动作尚未启用'
                    return
        self.turn_ready = True
        if getattr(live, 'studio_tool_enabled', False):
            return
        if self.plan or self.preset or self.dispatched or not self.enabled():
            return
        if live.mini_gesture_tool_enabled and not (self.used_mini_tool and live.cfg.get('deepseek_key')):
            return
        self.plan = asyncio.create_task(self._decide(item, body))

    async def _decide(self, item, body):
        live = self.live
        c = live.controller
        try:
            live.motion.check()
            if live.motion.kind != 'call_idle' and live.motion.task and not live.motion.task.done():
                self.note = '上一动作尚在执行，本轮仅语音'
                return
            if body == 'go2' and not c.simulation('go2'):
                live.motion.require_go2_link()
            self.note = '正在按对话选择动作'
            catalog = self.catalog(body)
            if not catalog:
                self.note = '本轮仅语音'
                return
            messages = c.memory.context(body)[1:][-6:]
            preset = await c.providers.choose_call_action(messages, body, catalog)
            if self.item == item and self.enabled() and not self.preset and not self.dispatched:
                self._select(body, preset, 'context_planner')
        except (ProviderError, ValueError) as exc:
            if self.item == item:
                self.note = str(exc)
                c.emit('call_gesture_decision_failed', body=body, reason=self.note)
        except Exception as exc:
            if self.item == item:
                self.note = '动作决策遇到程序错误，本轮仅语音'
                c.emit('call_gesture_decision_failed', body=body, reason=type(exc).__name__)

    async def tick(self):
        live = self.live
        reply = live.playback
        if not self.turn_ready or not reply or reply['user_item'] != self.item:
            return
        body, item = live.body, self.item

        def stream_playing():
            return (live.body == body and self.item == item and self.turn_ready
                    and live.playback is reply and not reply['barged'] and live.source is not None
                    and live.source.streaming and live.source.started
                    and live.source.request_id == reply['request'])

        if self.expression_id:
            if self.studio_agent_enabled() and stream_playing():
                expr_id = self.expression_id
                self.expression_id = None
                self.dispatched = True
                try:
                    result = await live.studio.run_agent_expression(body, expr_id, self.trigger_text)
                    if result['mode'] == 'robot' and live.motion:
                        live.motion_task = live.motion.task
                    self.note = f"正在表达「{result['design']['name']}」"
                    await live._tell({
                        'type': 'agent_expression',
                        'body': body,
                        'mode': result['mode'],
                        'run_id': result['run_id'],
                        'design': result['design'],
                        'summary': result['summary'],
                    })
                except ValueError as exc:
                    self.note = str(exc)
                    live.controller.emit('call_expression_skipped', body=body, design_id=expr_id, reason=self.note)
            return

        if not self.preset:
            return

        def allowed():
            return self.enabled() and stream_playing()

        if allowed():
            try:
                task = await live.motion.start_call_gesture(body, self.preset, allowed)
                if task:
                    self.preset, self.dispatched = None, True
                    live.motion_task = task
            except ValueError as exc:
                self.note = str(exc)
                self.preset = None

    async def _dispatch_presence(self, moment):
        live = self.live
        result = await live.studio.run_autonomous_presence(live.body, moment)
        if not result:
            return False
        if result['mode'] == 'robot' and live.motion:
            live.motion_task = live.motion.task
        self.note = f"自主{_MOMENT_NAMES.get(moment, '在场')}「{result['design']['name']}」"
        await live._tell({
            'type': 'agent_expression',
            'body': result['body'],
            'mode': result['mode'],
            'kind': moment,
            'source': result['source'],
            'run_id': result['run_id'],
            'design': result['design'],
            'summary': result['summary'],
        })
        return True

    async def tick_autonomy(self):
        """L1 autonomous presence (listening / thinking / quiet idle) & L2 proactive silence check-in."""
        live = self.live
        if not self.studio_agent_enabled():
            return
        studio = live.studio
        level = getattr(studio, 'autonomy_level', 'manual')
        if level not in ('presence', 'proactive'):
            return
        now = time.monotonic()
        body = live.body or 'reachy'

        # L1a: gentle non-verbal listening backchannel while user speaks continuously
        if (live.phase == 'user_speaking' and self.user_speech_started_at is not None
                and self.item and self.backchannel_item != self.item
                and now - self.user_speech_started_at >= BACKCHANNEL_SPEAK_SECONDS):
            self.backchannel_item = self.item
            await self._dispatch_presence('listening')
            return

        # L1b: subtle thinking micro-cue right after user stops speaking, before reply audio starts
        if (live.phase == 'thinking' and live.user_stopped_at is not None
                and self.item and self.thinking_item != self.item
                and live.playback is None and now - live.user_stopped_at >= THINKING_CUE_SECONDS):
            self.thinking_item = self.item
            await self._dispatch_presence('thinking')
            return

        # L2 & L1c: only act when completely calm & listening
        if live.phase != 'listening' or live.response is not None or live.playback is not None:
            return

        # L2: proactive silence check-in via Qwen3.8 Realtime (strictly capped at max 1 until user replies)
        if (level == 'proactive' and getattr(live, 'studio_tool_enabled', False)
                and live.client is not None
                and self.proactive_sent < PROACTIVE_MAX_UNANSWERED
                and now - self.last_activity_at >= studio.proactive_seconds):
            self.proactive_sent += 1
            self.last_activity_at = now
            studio.companion_state['proactive_count'] = studio.companion_state.get('proactive_count', 0) + 1
            proactive_item = 'proactive_' + uuid.uuid4().hex[:10]
            live.speech_item = live.reply_item = proactive_item
            self.reset_turn(proactive_item, wait_for_transcript=False)
            self.trigger_text = f'[沉默 {studio.proactive_seconds} 秒自主陪伴]'
            cue = (
                f'[自主在场观察：双方已经安静了约 {studio.proactive_seconds} 秒，用户暂未开口。'
                '请你结合此前对话与当前身体状态自然判断：可以调用 trigger_expression 做一个温和的陪伴动作，'
                '并用极简、轻柔的一句话关心或延续刚才的话题；不要催促用户，不要提及这条系统观察。]'
            )
            self.note = f'沉默 {studio.proactive_seconds} 秒，发起轻柔陪伴'
            live.controller.emit('call_proactive_initiated', body=body, silence_seconds=studio.proactive_seconds)
            await live._tell({
                'type': 'agent_status', 'kind': 'proactive', 'body': body,
                'message': f'🌱 沉默约 {studio.proactive_seconds} 秒，Agent 自主发起一次轻柔陪伴…',
            })
            await live.client.send({'type': 'conversation.item.create', 'item': {
                'type': 'message', 'role': 'user',
                'content': [{'type': 'input_text', 'text': cue}],
            }})
            await live.client.send({'type': 'response.create'})
            return

        # L1c: subtle quiet idle alive presence
        if now >= self.next_presence_at:
            low = IDLE_PRESENCE_MIN.get(body, 8.0)
            high = IDLE_PRESENCE_MAX.get(body, 14.0)
            self.next_presence_at = now + random.uniform(low, high)
            await self._dispatch_presence('idle')

    async def tick_idle(self):
        live = self.live

        def allowed():
            return (live.body == 'reachy' and self.enabled() and not live.controller.simulation('reachy')
                    and live.phase in ('listening', 'speaking') and not self.preset and not self.dispatched
                    and (not self.plan or self.plan.done()))

        if not allowed() or time.monotonic() < self.next_idle:
            return
        self.next_idle = time.monotonic() + MINI_IDLE_INTERVAL
        try:
            task = await live.motion.start_call_idle(allowed)
            if task:
                live.motion_task = task
        except ValueError:
            return
