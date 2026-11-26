"""Go2 motion catalog cross-referenced with Unitree's SDK2 & MCF WebRTC sport APIs.

Every label describes physical movement only (neutral wording for workshop materials).
Standing-attitude presets stay strictly inside the 2026-11-21 tested envelope:
pitch ±10°, roll ±12°, yaw ±10°. Bounded micro-steps stay ≤0.15 m/s / ≤0.4 rad/s for ≤1.1 s
and require explicit open-space unlock before hardware dispatch.
"""

GO2_CATEGORIES = [
    "站姿俯仰与点探",
    "站姿侧倾与转体",
    "内置全身与前脚",
    "坐卧姿态转换",
    "受控微步与转向",
]

# Legacy symmetric standing-attitude gestures (radians: roll, pitch, yaw).
GO2_POSES = {
    'squat': (0.0, 0.1745, 0.0),
    'sway': (0.2094, 0.0, 0.12564),
    'twist': (0.0, 0.0, 0.1745),
}

# Keyframe-based standing-attitude gestures (degrees: pitch/roll/yaw, always returning to rest).
# Convention matches Studio: +pitch lifts front, +roll tilts dog's right, +yaw turns dog's left.
GO2_POSE_KEYFRAMES = {
    'dip_hold': [
        {'pitch': -9.0, 'seconds': 0.7},
        {'pitch': -9.0, 'seconds': 0.9},
    ],
    'lift_hold': [
        {'pitch': 9.0, 'seconds': 0.7},
        {'pitch': 9.0, 'seconds': 0.9},
    ],
    'double_nod': [
        {'pitch': -8.0, 'seconds': 0.4},
        {'pitch': 1.0, 'seconds': 0.35},
        {'pitch': -8.0, 'seconds': 0.4},
        {'pitch': 0.0, 'seconds': 0.45},
    ],
    'slow_breathe': [
        {'pitch': 5.0, 'seconds': 1.2},
        {'pitch': -5.0, 'seconds': 1.5},
        {'pitch': 4.0, 'seconds': 1.1},
    ],
    'tilt_hold': [
        {'roll': 11.0, 'yaw': 5.0, 'seconds': 0.8},
        {'roll': 11.0, 'yaw': 5.0, 'seconds': 1.0},
    ],
    'scan_yaw': [
        {'yaw': 9.0, 'seconds': 0.7},
        {'yaw': 9.0, 'seconds': 0.6},
        {'yaw': -9.0, 'seconds': 1.0},
        {'yaw': -9.0, 'seconds': 0.6},
    ],
    'quick_shake': [
        {'yaw': 8.0, 'seconds': 0.35},
        {'yaw': -8.0, 'seconds': 0.45},
        {'yaw': 8.0, 'seconds': 0.45},
        {'yaw': -8.0, 'seconds': 0.45},
    ],
    'circle_sway': [
        {'pitch': -7.0, 'seconds': 0.7},
        {'roll': 10.0, 'yaw': 4.0, 'seconds': 0.8},
        {'pitch': 7.0, 'seconds': 0.8},
        {'roll': -10.0, 'yaw': -4.0, 'seconds': 0.8},
    ],
}

# Paired stance transitions (enter API -> hold -> recover API back to standing).
GO2_STANCES = {
    'sit_hold': {'enter': 1009, 'recover': 1010, 'hold_seconds': 2.0},
    'lie_hold': {'enter': 1005, 'recover': 1004, 'hold_seconds': 2.0},
}

# Bounded micro-step locomotion (velocity m/s or rad/s, short duration, always StopMove 1003).
GO2_MOVE_STEPS = {
    'step_forward': {'vx': 0.15, 'vy': 0.0, 'vyaw': 0.0, 'seconds': 1.0},
    'step_back':    {'vx': -0.15, 'vy': 0.0, 'vyaw': 0.0, 'seconds': 1.0},
    'step_left':    {'vx': 0.0, 'vy': 0.12, 'vyaw': 0.0, 'seconds': 1.0},
    'step_right':   {'vx': 0.0, 'vy': -0.12, 'vyaw': 0.0, 'seconds': 1.0},
    'turn_left':    {'vx': 0.0, 'vy': 0.0, 'vyaw': 0.4, 'seconds': 1.1},
    'turn_right':   {'vx': 0.0, 'vy': 0.0, 'vyaw': -0.4, 'seconds': 1.1},
}

GO2_PRESETS = {
    # --- Original 7 keys preserved in order for backward compatibility ---
    'stretch': {
        'label': '伸展身体', 'api_id': 1017, 'sdk': 'Stretch', 'mapping': 'official',
        'tier': 'verified', 'seconds': 6.0, 'category': '内置全身与前脚', 'icon': 'stance',
        'parts': '全身 · 伸展', 'detail': '官方 Stretch：前身下压伸展，再站回',
    },
    'squat': {
        'label': '前后俯仰', 'api_id': 1007, 'sdk': 'BalanceStand + Euler', 'mapping': 'pose',
        'tier': 'verified', 'seconds': 5.0, 'category': '站姿俯仰与点探', 'icon': 'nod',
        'parts': '原地 · 俯仰', 'detail': '四脚站立，机身前后俯仰约 ±10° 后回正',
    },
    'bow': {
        'label': '刨地', 'api_id': 1029, 'sdk': 'Scrape', 'mapping': 'official',
        'tier': 'verified', 'seconds': 4.0, 'category': '内置全身与前脚', 'icon': 'paw',
        'parts': '前脚 · 交替', 'detail': '官方 Scrape：前脚刨地（现场有人看作挥手）',
    },
    'heart': {
        'label': '前脚比划', 'api_id': 1036, 'sdk': 'Heart', 'mapping': 'official',
        'tier': 'verified', 'seconds': 5.0, 'category': '内置全身与前脚', 'icon': 'paw',
        'parts': '双前脚 · 抬起', 'detail': '官方 Heart：双前脚抬起比划一个形状后放下',
    },
    'sway': {
        'label': '左右摆身', 'api_id': 1007, 'sdk': 'BalanceStand + Euler', 'mapping': 'pose',
        'tier': 'verified', 'seconds': 5.0, 'category': '站姿侧倾与转体', 'icon': 'tilt',
        'parts': '原地 · 侧倾+转体', 'detail': '四脚站立，左右侧倾约 ±12° 并同向转体后回正',
    },
    'twist': {
        'label': '原地转体', 'api_id': 1007, 'sdk': 'BalanceStand + Euler', 'mapping': 'pose',
        'tier': 'verified', 'seconds': 5.0, 'category': '站姿侧倾与转体', 'icon': 'turn',
        'parts': '原地 · 偏航', 'detail': '四脚站立，机身左右转动约 ±10° 后回正',
    },
    'handshake': {
        'label': '抬前脚摆动', 'api_id': 1016, 'sdk': 'Hello', 'mapping': 'official',
        'tier': 'verified', 'seconds': 4.0, 'category': '内置全身与前脚', 'icon': 'paw',
        'parts': '单前脚 · 摆动', 'detail': '官方 Hello：抬起一只前脚摆动后放下',
    },

    # --- Additional MCF built-in gestures (require quick field verification) ---
    'content': {
        'label': '原地轻晃', 'api_id': 1020, 'sdk': 'Content', 'mapping': 'official',
        'tier': 'mcf_untested', 'seconds': 4.5, 'category': '内置全身与前脚', 'icon': 'wave',
        'parts': '原地 · 全身轻摇', 'detail': '官方 Content：原地轻快起伏与躯干摇晃后回正（待实机快测）',
    },
    'dance1': {
        'label': '连续律动 1', 'api_id': 1022, 'sdk': 'Dance1', 'mapping': 'official',
        'tier': 'mcf_untested', 'seconds': 10.0, 'category': '内置全身与前脚', 'icon': 'wave',
        'parts': '全身 · 多拍律动', 'detail': '官方 Dance1：多拍连续节奏律动，需约 1.5 m 空地（待实机快测）',
    },
    'dance2': {
        'label': '连续律动 2', 'api_id': 1023, 'sdk': 'Dance2', 'mapping': 'official',
        'tier': 'mcf_untested', 'seconds': 10.0, 'category': '内置全身与前脚', 'icon': 'wave',
        'parts': '全身 · 进阶律动', 'detail': '官方 Dance2：第二套多拍节奏律动，需约 1.5 m 空地（待实机快测）',
    },

    # --- Paired stance transitions (M1 G4: sit / lie down and auto-recover) ---
    'sit_hold': {
        'label': '坐下停顿起身', 'api_id': 1009, 'sdk': 'Sit + RiseSit', 'mapping': 'stance',
        'tier': 'mcf_untested', 'seconds': 5.5, 'category': '坐卧姿态转换', 'icon': 'stance',
        'parts': '后坐 · 自动回站', 'detail': '官方 Sit → 停顿 2 秒 → RiseSit：后腿坐下停驻后自动起立（待实机快测）',
    },
    'lie_hold': {
        'label': '伏低停顿起身', 'api_id': 1005, 'sdk': 'StandDown + StandUp', 'mapping': 'stance',
        'tier': 'mcf_untested', 'seconds': 6.0, 'category': '坐卧姿态转换', 'icon': 'stance',
        'parts': '伏低 · 自动回站', 'detail': '官方 StandDown → 停顿 2 秒 → StandUp：伏低贴地停驻后自动站起（待实机快测）',
    },

    # --- Verified-envelope standing-attitude combinations (1002 + 1007) ---
    'dip_hold': {
        'label': '前倾停顿回正', 'api_id': 1007, 'sdk': 'BalanceStand + Euler', 'mapping': 'pose',
        'tier': 'verified', 'seconds': 3.1, 'category': '站姿俯仰与点探', 'icon': 'nod',
        'parts': '原地 · 前端压低', 'detail': '四脚站立，前端压低约 9° 停顿后缓回中立',
    },
    'lift_hold': {
        'label': '抬头停顿回正', 'api_id': 1007, 'sdk': 'BalanceStand + Euler', 'mapping': 'pose',
        'tier': 'verified', 'seconds': 3.1, 'category': '站姿俯仰与点探', 'icon': 'nod',
        'parts': '原地 · 前端抬起', 'detail': '四脚站立，前端抬起约 9° 停顿后缓回中立',
    },
    'double_nod': {
        'label': '两次短促俯仰', 'api_id': 1007, 'sdk': 'BalanceStand + Euler', 'mapping': 'pose',
        'tier': 'verified', 'seconds': 2.8, 'category': '站姿俯仰与点探', 'icon': 'nod',
        'parts': '原地 · 连续点探', 'detail': '四脚站立，前端短促下压两次（约 8°）后回正',
    },
    'slow_breathe': {
        'label': '缓慢呼吸起伏', 'api_id': 1007, 'sdk': 'BalanceStand + Euler', 'mapping': 'pose',
        'tier': 'verified', 'seconds': 4.8, 'category': '站姿俯仰与点探', 'icon': 'antenna',
        'parts': '原地 · 低幅缓动', 'detail': '四脚站立，前端 ±5° 慢速周期起伏，用于安静等待',
    },
    'tilt_hold': {
        'label': '单侧歪身停顿', 'api_id': 1007, 'sdk': 'BalanceStand + Euler', 'mapping': 'pose',
        'tier': 'verified', 'seconds': 3.4, 'category': '站姿侧倾与转体', 'icon': 'tilt',
        'parts': '原地 · 侧倾停驻', 'detail': '四脚站立，向一侧倾斜约 11° 配微转向停顿后回正',
    },
    'scan_yaw': {
        'label': '左右停顿扫视', 'api_id': 1007, 'sdk': 'BalanceStand + Euler', 'mapping': 'pose',
        'tier': 'verified', 'seconds': 4.2, 'category': '站姿侧倾与转体', 'icon': 'turn',
        'parts': '原地 · 左右停看', 'detail': '四脚站立，机身先左转停驻再右转停驻后回正',
    },
    'quick_shake': {
        'label': '快速左右转体', 'api_id': 1007, 'sdk': 'BalanceStand + Euler', 'mapping': 'pose',
        'tier': 'verified', 'seconds': 2.9, 'category': '站姿侧倾与转体', 'icon': 'burst',
        'parts': '原地 · 快节奏偏航', 'detail': '四脚站立，机身快速左右往返转动两次（±8°）后回正',
    },
    'circle_sway': {
        'label': '躯干画圆摆动', 'api_id': 1007, 'sdk': 'BalanceStand + Euler', 'mapping': 'pose',
        'tier': 'verified', 'seconds': 4.3, 'category': '站姿侧倾与转体', 'icon': 'wave',
        'parts': '原地 · 俯仰+侧倾', 'detail': '四脚站立，俯仰与侧倾依次衔接画圆后回正',
    },

    # --- Bounded micro-step locomotion (M1 G1/G2; open-space safety lock on hardware) ---
    'step_forward': {
        'label': '小步前进', 'api_id': 1008, 'sdk': 'Move + StopMove', 'mapping': 'move',
        'tier': 'move_bounded', 'seconds': 2.2, 'category': '受控微步与转向', 'icon': 'step',
        'parts': '移动 · 前进 ~15cm', 'detail': '限速 0.15 m/s 向前移动约 15 cm 后停止（实机需解锁空地微步）',
    },
    'step_back': {
        'label': '小步后退', 'api_id': 1008, 'sdk': 'Move + StopMove', 'mapping': 'move',
        'tier': 'move_bounded', 'seconds': 2.2, 'category': '受控微步与转向', 'icon': 'step',
        'parts': '移动 · 后退 ~15cm', 'detail': '限速 0.15 m/s 向后退约 15 cm 后停止（实机需解锁空地微步）',
    },
    'step_left': {
        'label': '左小侧步', 'api_id': 1008, 'sdk': 'Move + StopMove', 'mapping': 'move',
        'tier': 'move_bounded', 'seconds': 2.2, 'category': '受控微步与转向', 'icon': 'step',
        'parts': '移动 · 左侧 ~12cm', 'detail': '限速 0.12 m/s 向狗自身左侧平移约 12 cm 后停止（实机需解锁空地微步）',
    },
    'step_right': {
        'label': '右小侧步', 'api_id': 1008, 'sdk': 'Move + StopMove', 'mapping': 'move',
        'tier': 'move_bounded', 'seconds': 2.2, 'category': '受控微步与转向', 'icon': 'step',
        'parts': '移动 · 右侧 ~12cm', 'detail': '限速 0.12 m/s 向狗自身右侧平移约 12 cm 后停止（实机需解锁空地微步）',
    },
    'turn_left': {
        'label': '原地左转', 'api_id': 1008, 'sdk': 'Move + StopMove', 'mapping': 'move',
        'tier': 'move_bounded', 'seconds': 2.3, 'category': '受控微步与转向', 'icon': 'turn',
        'parts': '转向 · 左转 ~25°', 'detail': '限速 0.4 rad/s 原地向左转向约 25° 后停止（实机需解锁空地微步）',
    },
    'turn_right': {
        'label': '原地右转', 'api_id': 1008, 'sdk': 'Move + StopMove', 'mapping': 'move',
        'tier': 'move_bounded', 'seconds': 2.3, 'category': '受控微步与转向', 'icon': 'turn',
        'parts': '转向 · 右转 ~25°', 'detail': '限速 0.4 rad/s 原地向右转向约 25° 后停止（实机需解锁空地微步）',
    },
}

# Explicit risk & Agent-executability classification:
# Stationary verified actions (standing Euler poses + verified paw/stretch gestures) are safe for Agent.
# Locomotion, multi-beat dances, and sit/lie stance drops are tagged high_risk and blocked for hardware Agent.
_HIGH_RISK_META = {
    'dance1': ('高风险·大幅律动', '大幅多拍律动需约 1.5 m 空地，禁止 Agent 实机自动触发'),
    'dance2': ('高风险·大幅律动', '大幅多拍律动需约 1.5 m 空地，禁止 Agent 实机自动触发'),
    'sit_hold': ('高风险·重心起落', '涉及坐下大幅重心切换，禁止 Agent 实机自动触发'),
    'lie_hold': ('高风险·重心起落', '涉及伏低贴地大幅重心切换，禁止 Agent 实机自动触发'),
}
for _key, _info in GO2_PRESETS.items():
    if _info['mapping'] == 'move':
        _info['risk'] = 'high_risk'
        _info['risk_label'] = '高风险·移动位移'
        _info['agent_allowed'] = False
        _info['agent_block_reason'] = '涉及地面位移或转向，禁止 Agent 实机自动触发'
    elif _key in _HIGH_RISK_META:
        _label, _reason = _HIGH_RISK_META[_key]
        _info['risk'] = 'high_risk'
        _info['risk_label'] = _label
        _info['agent_allowed'] = False
        _info['agent_block_reason'] = _reason
    elif _info.get('tier') != 'verified':
        _info['risk'] = 'untested'
        _info['risk_label'] = '待实机快测'
        _info['agent_allowed'] = False
        _info['agent_block_reason'] = '尚未完成现场实机核验，暂不开放给 Agent 自动触发'
    else:
        _info['risk'] = 'safe'
        _info['risk_label'] = ''
        _info['agent_allowed'] = True
        _info['agent_block_reason'] = ''

GO2_DEFAULTS = ('stretch', 'squat', 'bow', 'heart', 'sway', 'twist', 'handshake')
GO2_RECOMMENDED = (
    'handshake', 'stretch', 'squat', 'sway', 'twist', 'heart', 'bow',
    'dip_hold', 'lift_hold', 'tilt_hold', 'slow_breathe', 'content',
)

SOURCES = [
    'https://github.com/unitreerobotics/unitree_sdk2_python/blob/master/unitree_sdk2py/go2/sport/sport_client.py',
    'https://github.com/unitreerobotics/unitree_sdk2_python/blob/master/unitree_sdk2py/go2/sport/sport_api.py',
    'https://github.com/unitreerobotics/unitree_sdk2/blob/main/include/unitree/robot/go2/sport/sport_api.hpp',
]
