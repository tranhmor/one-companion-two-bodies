"""Public gesture meanings offered to the dialogue model; no motor parameters."""
from .go2_catalog import GO2_PRESETS
from .mini_catalog import MINI_ACTIONS, MINI_DEFAULTS

MINI_MEANINGS = {
    'simple_nod': ('点头', '确认、倾听、赞同'),
    'cheerful1': ('开心', '欢迎、积极回应、轻松鼓励'),
    'head_tilt_roll': ('歪头摆动', '好奇、思考、轻微不确定'),
    'dance1': ('欢快舞动', '轻快庆祝或用户邀请活动'),
    'sleep1': ('睡觉', '明确的困倦、休息或睡觉表演'),
    'lonely1': ('委屈', '用户明确邀请的表演；不施加情绪压力'),
    'furious1': ('生气', '用户明确邀请的生气表演；不用于攻击或责怪用户'),
}
GO2_MEANINGS = {
    'stretch': '活动身体、放松、休息前后伸展',
    'bow': '用户邀请的刨地表演',
    'heart': '用户欢迎的友好、感谢、积极情绪',
    'handshake': '打招呼、友好回应',
    'squat': '四脚站立时前后俯仰，做完回正',
    'sway': '四脚站立时左右侧倾并轻微转体，做完回正',
    'twist': '四脚站立时左右转动机身，做完回正',
    'content': '原地轻快起伏与躯干摇晃后回正',
    'dance1': '多拍连续节奏律动',
    'dance2': '第二套多拍节奏律动',
    'sit_hold': '后腿坐下停顿后自动起立',
    'lie_hold': '伏低贴地停顿后自动站起',
    'dip_hold': '四脚站立，前端压低停顿后回正',
    'lift_hold': '四脚站立，前端抬起停顿后回正',
    'double_nod': '四脚站立，前端两次短促俯仰后回正',
    'slow_breathe': '四脚站立，慢速低幅呼吸起伏',
    'tilt_hold': '四脚站立，单侧倾身停顿后回正',
    'scan_yaw': '四脚站立，左右停顿扫视后回正',
    'quick_shake': '四脚站立，快速左右往返转体后回正',
    'circle_sway': '四脚站立，俯仰与侧倾衔接画圆后回正',
    'step_forward': '低速向前移动一小步后停止',
    'step_back': '低速向后退一小步后停止',
    'step_left': '低速向左横移一小步后停止',
    'step_right': '低速向右横移一小步后停止',
    'turn_left': '低速原地向左转向约 25° 后停止',
    'turn_right': '低速原地向右转向约 25° 后停止',
}


def model_catalog(body, mini_featured=None):
    if body == 'go2':
        return [{'id': key, 'name': action['label'], 'meaning': GO2_MEANINGS.get(key, action.get('detail', ''))}
                for key, action in GO2_PRESETS.items() if action['api_id'] is not None]
    keys = MINI_DEFAULTS if mini_featured is None else mini_featured
    return [
        {'id': key, 'name': MINI_ACTIONS[key]['label'],
         'meaning': MINI_MEANINGS.get(key, ('', MINI_ACTIONS[key]['label']))[1],
         'seconds': MINI_ACTIONS[key]['seconds']}
        for key in keys
    ]
