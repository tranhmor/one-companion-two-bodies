"""Behavior studio (编排设计): one nonverbal expression designed for both bodies.

Participants write the moment or intent, compose a timeline per body (gestures, custom poses,
pauses and short sounds, plus free notes on space / contact / appearance), preview it on screen,
rehearse it inside the real shared conversation and keep every saved version.

Designs and run records are research data: they live in the personal runtime folder
(``<data>/workshop/studio``), never in the project. Every saved version is kept; a robot run
stores the exact plan it executed, so the research log can tell design from execution.

Only what the robots can actually do is offered: preset gestures can repeat but have no speed
or amplitude (the Reachy service plays recorded moves as recorded); custom poses use the tested
angle ranges. Names are factual, never emotional, as the workshop materials require.
"""
import asyncio
import contextlib
import csv
import io
import json
import math
from pathlib import Path
import re
import struct
import time
import uuid
import wave
from datetime import datetime, timezone

from .mini_catalog import (MINI_ACTIONS, MINI_CATEGORIES, MINI_RECOMMENDED, PRESETS as MINI_PRESETS)
from .go2_catalog import (GO2_CATEGORIES, GO2_MOVE_STEPS, GO2_POSE_KEYFRAMES,
                          GO2_PRESETS, GO2_RECOMMENDED)

BODIES = ("reachy", "go2")
NAMES = {"reachy": "Mini", "go2": "Go2"}

# Full neutral-labeled catalog for both bodies: all 104 official Mini recordings and all 26 Go2 actions.
# Recommended items are surfaced first in the quick palette; the rest live in the Action Library Drawer.
_MINI_ORDER = list(dict.fromkeys((*MINI_RECOMMENDED, *MINI_ACTIONS)))
_GO2_ORDER = list(dict.fromkeys((*GO2_RECOMMENDED, *GO2_PRESETS)))
_MINI_REC_SET = set(MINI_RECOMMENDED)
_GO2_REC_SET = set(GO2_RECOMMENDED)

GESTURES = {
    "reachy": [
        {
            "id": key,
            "label": MINI_ACTIONS[key]["neutral_label"],
            "raw_label": MINI_ACTIONS[key]["label"],
            "detail": MINI_ACTIONS[key]["detail"],
            "category": MINI_ACTIONS[key]["category"],
            "icon": MINI_ACTIONS[key]["icon"],
            "parts": MINI_ACTIONS[key]["parts"],
            "spans": MINI_ACTIONS[key]["spans"],
            "library": MINI_ACTIONS[key]["library"],
            "seconds": MINI_PRESETS[key][2],
            "featured": key in _MINI_REC_SET,
            "risk": "safe",
            "risk_label": "",
            "agent_allowed": True,
            "agent_block_reason": "",
        }
        for key in _MINI_ORDER
    ],
    "go2": [
        {
            "id": key,
            "label": GO2_PRESETS[key]["label"],
            "raw_label": GO2_PRESETS[key]["label"],
            "detail": GO2_PRESETS[key]["detail"],
            "category": GO2_PRESETS[key]["category"],
            "icon": GO2_PRESETS[key]["icon"],
            "parts": GO2_PRESETS[key]["parts"],
            "mapping": GO2_PRESETS[key]["mapping"],
            "tier": GO2_PRESETS[key]["tier"],
            "risk": GO2_PRESETS[key].get("risk", "safe"),
            "risk_label": GO2_PRESETS[key].get("risk_label", ""),
            "agent_allowed": GO2_PRESETS[key].get("agent_allowed", True),
            "agent_block_reason": GO2_PRESETS[key].get("agent_block_reason", ""),
            "sdk": GO2_PRESETS[key]["sdk"],
            "seconds": GO2_PRESETS[key]["seconds"],
            "featured": key in _GO2_REC_SET,
            **({"keyframes": GO2_POSE_KEYFRAMES[key]} if key in GO2_POSE_KEYFRAMES else {}),
            **({"move": GO2_MOVE_STEPS[key]} if key in GO2_MOVE_STEPS else {}),
        }
        for key in _GO2_ORDER
    ],
}
GESTURE_IDS = {body: {item["id"]: item for item in items} for body, items in GESTURES.items()}
assert all(key in GO2_PRESETS for key in GESTURE_IDS["go2"])

# Custom pose axes in degrees: (key, label, minimum, maximum). Positive means the first word of
# the label. Mini faces the user at the desk, so its left / right are as the user sees them;
# Go2 changes orientation while walking, so its directions are the dog's own.
# Go2 limits stay inside the 2026-11-21 tested envelope.
POSE_AXES = {
    "reachy": [("pitch", "抬头 / 低头", -25, 25), ("yaw", "头转向你的左边 / 右边", -40, 40),
               ("roll", "头歪向你的左边 / 右边", -20, 20), ("body_yaw", "身体转向你的左边 / 右边", -30, 30),
               ("left", "你左边那根触角", -35, 35), ("right", "你右边那根触角", -35, 35)],
    "go2": [("pitch", "机身前端抬起 / 压低", -10, 10), ("roll", "向狗自己的右侧 / 左侧倾", -12, 12),
            ("yaw", "转向狗自己的左边 / 右边", -10, 10)],
}
AXIS_LIMITS = {body: {key: (low, high) for key, _, low, high in axes} for body, axes in POSE_AXES.items()}

GO2_POSE_TEMPLATES = [
    {"id": "pitch", "name": "前后俯仰", "frames": [
        {"pitch": 6, "seconds": 1}, {"pitch": -6, "seconds": 1.6},
    ]},
    {"id": "sway", "name": "左右摆身", "frames": [
        {"roll": 8, "yaw": 4.8, "seconds": 1}, {"roll": -8, "yaw": -4.8, "seconds": 1.6},
    ]},
    {"id": "twist", "name": "原地转体", "frames": [
        {"yaw": 6, "seconds": 1}, {"yaw": -6, "seconds": 1.6},
    ]},
    {"id": "lean", "name": "单侧倾身", "frames": [
        {"roll": 8, "seconds": 1}, {"roll": 8, "seconds": 0.7},
    ]},
]

MOTION_CARDS = {
    "go2": [
        {"id": "pitch", "name": "前后俯仰", "axis": "pitch", "frames": [
            {"pitch": .5, "seconds": 1}, {"pitch": -.5, "seconds": 1.6}]},
        {"id": "sway", "name": "左右摆身", "axis": "roll", "frames": [
            {"roll": .5, "yaw": .3, "seconds": 1}, {"roll": -.5, "yaw": -.3, "seconds": 1.6}]},
        {"id": "twist", "name": "原地转体", "axis": "yaw", "frames": [
            {"yaw": .5, "seconds": 1}, {"yaw": -.5, "seconds": 1.6}]},
        {"id": "lean", "name": "单侧倾身", "axis": "roll", "frames": [
            {"roll": 1, "seconds": 1}, {"roll": 1, "seconds": .7}]},
    ],
    "reachy": [
        {"id": "simple_nod", "name": "点头", "axis": "pitch", "frames": [
            {"pitch": .5, "seconds": .65}, {"pitch": -.5, "seconds": .65}]},
        {"id": "head_tilt_roll", "name": "歪头摆动", "axis": "roll", "frames": [
            {"roll": .5, "seconds": .65}, {"roll": -.5, "seconds": .65}]},
        {"id": "cheerful1", "name": "轻快摆动", "axis": "yaw", "frames": [
            {"yaw": .5, "roll": -.2, "seconds": .6}, {"yaw": -.5, "roll": .2, "seconds": .6}]},
        {"id": "dance1", "name": "连续舞动", "axis": "yaw", "frames": [
            {"yaw": .5, "left": -.35, "right": .35, "seconds": .6},
            {"yaw": -.5, "left": .35, "right": -.35, "seconds": .6},
            {"yaw": .5, "pitch": .25, "seconds": .6}]},
    ],
}
CARD_ANGLE = (10, 30)
CARD_SPEED = (.75, 2)


def card_hardware_angle(body, card):
    limits = AXIS_LIMITS[body]
    return min(CARD_ANGLE[1], math.floor(min(
        (limits[axis][1] if ratio > 0 else limits[axis][0]) / ratio
        for frame in card["frames"] for axis, ratio in frame.items()
        if axis in limits and ratio
    )))

# Short non-verbal sounds, rendered as WAV for both the browser preview and the body speaker.
# Tone <= 0 renders a brief silence gap between pulses.
SOUNDS = [
    {"id": "soft", "label": "短提示音", "seconds": 0.35, "tones": [520]},
    {"id": "rise", "label": "上行双音", "seconds": 0.6, "tones": [440, 660]},
    {"id": "low", "label": "低柔短音", "seconds": 0.5, "tones": [280]},
    {"id": "fall", "label": "下行双音", "seconds": 0.6, "tones": [620, 400]},
    {"id": "double", "label": "轻快双拍", "seconds": 0.48, "tones": [520, 0, 520]},
    {"id": "triple_up", "label": "三连上行音", "seconds": 0.72, "tones": [400, 520, 680]},
    {"id": "hover", "label": "折返三音", "seconds": 0.72, "tones": [480, 580, 500]},
    {"id": "long_soft", "label": "柔和长音", "seconds": 0.95, "tones": [340]},
    {"id": "low_double", "label": "低沉双顿音", "seconds": 0.64, "tones": [250, 0, 210]},
]
SOUND_IDS = {item["id"]: item for item in SOUNDS}

LIMITS = {"clips": 24, "sounds": 8, "frames": 8, "pause": (0.1, 15.0), "frame": (0.1, 5.0),
          "repeat": (1, 4), "speed": (0.5, 2.0), "amplitude": (0.25, 1.5), "sound_at": (0.0, 60.0),
          "notes": 1000, "intent": 500, "name": 80, "members": 3, "go2_robot_clips": 4,
          "tone": 200, "reasons": 1000, "poses": 20, "key_note": 200, "idea": 300}
CHANGE_KINDS = {"design": "设计修改", "technical": "技术替代"}
POSE_SOURCES = ("manual", "recorded", "ai_draft")
TAKE_SAMPLES = 25 * 30  # a recorded take: at most 30 s of the 25 Hz controller trace
GROUP_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,24}$")
REST_SECONDS = 0.6


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _number(value, low, high, label):
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"{label}须在 {low:g}–{high:g} 之间")
    return float(value)


def _text(value, limit, label, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError(f"{label}最多 {limit} 字")
    value = value.strip()
    if required and not value:
        raise ValueError(f"请填写{label}")
    return value


def _clip_id(value):
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,40}", value) else uuid.uuid4().hex[:10]


def clean_team(value):
    if not isinstance(value, dict):
        raise ValueError("小组信息无效")
    group = value.get("group", "")
    if not isinstance(group, str) or not GROUP_PATTERN.fullmatch(group.strip()):
        raise ValueError("小组代号用 1–24 个字母、数字、横线或下划线，例如 G1")
    members = value.get("members", [])
    if isinstance(members, str):
        members = re.split(r"[\s,，、;+]+", members)
    if not isinstance(members, list):
        raise ValueError("参与者编号无效")
    ids = []
    for item in members:
        if not isinstance(item, str):
            raise ValueError("参与者编号无效")
        item = item.strip().upper()
        if not item:
            continue
        if not GROUP_PATTERN.fullmatch(item):
            raise ValueError("参与者编号用字母、数字、横线或下划线，例如 P01")
        if item not in ids:
            ids.append(item)
    if len(ids) > LIMITS["members"]:
        raise ValueError("一个小组最多填写 3 个参与者编号")
    return {"group": group.strip().upper(), "members": ids}


def clean_frame(body, frame):
    if not isinstance(frame, dict):
        raise ValueError("姿态格式无效")
    pose = {}
    for key, (low, high) in AXIS_LIMITS[body].items():
        value = frame.get(key, 0)
        pose[key] = round(_number(value, low, high, "姿态角度"), 1)
    pose["seconds"] = round(_number(frame.get("seconds", 0.8), *LIMITS["frame"], "姿态到达用时"), 2)
    return pose


def clean_clip(body, clip):
    """One clip; an optional ``key_note`` marks it as a key moment (关键节点) and says what it is for."""
    cleaned = _clean_clip(body, clip)
    note = _text(clip.get("key_note"), LIMITS["key_note"], "关键节点说明")
    return {**cleaned, "key_note": note} if note else cleaned


def _clean_clip(body, clip):
    if not isinstance(clip, dict):
        raise ValueError("片段格式无效")
    kind = clip.get("kind")
    cid = _clip_id(clip.get("id"))
    if kind == "gesture":
        preset = clip.get("preset")
        if preset not in GESTURE_IDS[body]:
            raise ValueError(f"{NAMES[body]} 没有这个预设动作")
        repeat = clip.get("repeat", 1)
        if type(repeat) is not int or not LIMITS["repeat"][0] <= repeat <= LIMITS["repeat"][1]:
            raise ValueError("重复次数为 1–4 次")
        return {"id": cid, "kind": "gesture", "preset": preset, "repeat": repeat}
    if kind == "pause":
        cleaned = {"id": cid, "kind": "pause", "seconds": round(_number(clip.get("seconds"), *LIMITS["pause"], "停顿"), 2)}
        # A 设想 (idea) block: something the bodies cannot do yet. Robots hold still for its length.
        if clip.get("idea") is not None:
            cleaned["idea"] = _text(clip.get("idea"), LIMITS["idea"], "设想说明")
            if clip.get("needs") == "human":
                cleaned["needs"] = "human"
        return cleaned
    if kind == "pose":
        template = clip.get("template")
        if template is not None:
            card = next((card for card in MOTION_CARDS[body] if card["id"] == template), None)
            if card is None:
                raise ValueError(f"{NAMES[body]} 没有这个动作卡")
            angle = round(_number(clip.get("angle"), *CARD_ANGLE, "目标角度"), 1)
            speed = round(_number(clip.get("speed"), *CARD_SPEED, "动作速度"), 2)
            frames = [{**{axis: round(frame.get(axis, 0) * angle, 1) for axis in AXIS_LIMITS[body]},
                       "seconds": frame["seconds"]} for frame in card["frames"]]
            return {"id": cid, "kind": "pose", "name": card["name"], "template": template,
                    "angle": angle, "speed": speed, "frames": frames,
                    "return_to_rest": True, "amplitude": 1}
        frames = clip.get("frames")
        if not isinstance(frames, list) or not 1 <= len(frames) <= LIMITS["frames"]:
            raise ValueError("自定义姿态需要 1–8 个关键姿态")
        cleaned = {"id": cid, "kind": "pose", "name": _text(clip.get("name"), 40, "姿态名称") or "自定义姿态",
                   "frames": [clean_frame(body, frame) for frame in frames],
                   "return_to_rest": clip.get("return_to_rest", True) is not False,
                   "speed": round(_number(clip.get("speed", 1), *LIMITS["speed"], "速度"), 2),
                   "amplitude": round(_number(clip.get("amplitude", 1), *LIMITS["amplitude"], "幅度"), 2)}
        # Where the keyframes came from: posed by hand, a recorded take, or an AI draft (research record).
        if clip.get("source") in POSE_SOURCES:
            cleaned["source"] = clip["source"]
            if clip["source"] == "recorded" and isinstance(clip.get("take"), str):
                cleaned["take"] = _clip_id(clip["take"])
        return cleaned
    raise ValueError("未知片段类型")


def clean_body(body, value):
    value = value if isinstance(value, dict) else {}
    clips = value.get("clips", [])
    sounds = value.get("sounds", [])
    if not isinstance(clips, list) or len(clips) > LIMITS["clips"]:
        raise ValueError(f"每个身体最多 {LIMITS['clips']} 个片段")
    if not isinstance(sounds, list) or len(sounds) > LIMITS["sounds"]:
        raise ValueError(f"每个身体最多 {LIMITS['sounds']} 个声音")
    cleaned_clips = [clean_clip(body, clip) for clip in clips]
    clip_ids = {clip["id"] for clip in cleaned_clips}
    cleaned_sounds = []
    for sound in sounds:
        if not isinstance(sound, dict) or sound.get("sound") not in SOUND_IDS:
            raise ValueError("声音无效")
        entry = {"id": _clip_id(sound.get("id")), "sound": sound["sound"],
                 "at": round(_number(sound.get("at", 0), *LIMITS["sound_at"], "声音开始时间"), 2)}
        # The editor may snap a sound to a block's start or end; ``at`` stays the time that plays.
        if isinstance(sound.get("anchor"), str) and sound["anchor"] in clip_ids:
            entry["anchor"] = sound["anchor"]
            entry["edge"] = "end" if sound.get("edge") == "end" else "start"
        cleaned_sounds.append(entry)
    return {"clips": cleaned_clips,
            "sounds": sorted(cleaned_sounds, key=lambda item: item["at"]),
            "notes": _text(value.get("notes"), LIMITS["notes"], "空间 / 接触 / 外观说明"),
            "tone": _text(value.get("tone"), LIMITS["tone"], "语气 / 情感表达")}


def clean_design(value):
    """A participant draft as the client sends it; identity and versions are added on save."""
    if not isinstance(value, dict):
        raise ValueError("方案格式无效")
    bodies = value.get("bodies") if isinstance(value.get("bodies"), dict) else {}
    moment = value.get("moment") or "reply"
    if not isinstance(moment, str) or moment not in DESIGN_MOMENTS:
        raise ValueError("触发场景无效")
    return {"name": _text(value.get("name"), LIMITS["name"], "方案名称"),
            "intent": _text(value.get("intent"), LIMITS["intent"], "触发 / 表达意图"),
            "moment": moment,
            "continuity": _text(value.get("continuity"), LIMITS["reasons"], "联系、差异与理由"),
            "alternatives": _text(value.get("alternatives"), LIMITS["reasons"], "备选方案"),
            "bodies": {body: clean_body(body, bodies.get(body)) for body in BODIES}}


def from_clip(design, body, start):
    """The same design with one body's timeline starting at clip ``start`` (局部重演).

    Sounds keep their place on the timeline: those before the cut are dropped, later ones move up.
    """
    if start in (None, 0):
        return design, 0
    clips = design["bodies"][body]["clips"]
    if type(start) is not int or not 0 <= start < len(clips):
        raise ValueError("从第几段开始无效")
    offset = sum(clip_seconds(body, clip) for clip in clips[:start])
    plan = dict(design["bodies"][body])
    plan["clips"] = clips[start:]
    plan["sounds"] = [{**sound, "at": round(sound["at"] - offset, 2)} for sound in plan["sounds"]
                      if sound["at"] >= offset]
    return {**design, "bodies": {**design["bodies"], body: plan}}, start


def clip_seconds(body, clip):
    if clip["kind"] == "pause":
        return clip["seconds"]
    if clip["kind"] == "gesture":
        return GESTURE_IDS[body][clip["preset"]]["seconds"] * clip["repeat"]
    seconds = sum(frame["seconds"] for frame in clip["frames"]) / clip["speed"]
    return seconds + (REST_SECONDS if clip["return_to_rest"] else 0)


def body_seconds(body, plan):
    end = sum(clip_seconds(body, clip) for clip in plan["clips"])
    sounds = [sound["at"] + SOUND_IDS[sound["sound"]]["seconds"] for sound in plan["sounds"]]
    return round(max([end, *sounds]), 2)


def has_content(design, body):
    plan = design["bodies"][body]
    return bool(plan["clips"] or plan["sounds"])


AGENT_MAX_CLIPS = {"reachy": 6, "go2": LIMITS["go2_robot_clips"]}
AGENT_MAX_SECONDS = {"reachy": 16.0, "go2": 14.0}
AGENT_COOLDOWN = {"reachy": 3.0, "go2": 6.0}
PRESENCE_COOLDOWN = {"reachy": 5.0, "go2": 10.0}
AUTONOMY_LEVELS = ("manual", "reactive", "presence", "proactive")
PROACTIVE_BOUNDS = (10, 90)
DESIGN_MOMENTS = {
    "reply": "对话回应",
    "listening": "倾听反馈",
    "thinking": "思考等待",
    "idle": "安静陪伴",
}

# Built-in ultra-gentle verified-envelope presence cues used when autonomy is in
# 'presence' or 'proactive' mode and no user-authored design is tagged for that moment.
BUILTIN_PRESENCE = {
    "reachy": {
        "listening": {
            "name": "倾听轻点", "intent": "用户说话时的自然倾听反馈",
            "clips": [{"id": "bp_r_listen", "kind": "pose", "name": "倾听轻点",
                       "return_to_rest": True, "speed": 1.0, "amplitude": 1.0,
                       "frames": [{"pitch": -8.0, "yaw": 0.0, "roll": 3.0, "body_yaw": 0.0,
                                   "left": 10.0, "right": 10.0, "seconds": 0.45}]}],
            "sounds": [], "notes": "", "tone": "",
        },
        "thinking": {
            "name": "微倾思考", "intent": "思考回复时的轻幅姿态",
            "clips": [{"id": "bp_r_think", "kind": "pose", "name": "微倾思考",
                       "return_to_rest": True, "speed": 1.0, "amplitude": 1.0,
                       "frames": [{"pitch": 5.0, "yaw": 8.0, "roll": 9.0, "body_yaw": 0.0,
                                   "left": 14.0, "right": -8.0, "seconds": 0.55}]}],
            "sounds": [], "notes": "", "tone": "",
        },
        "idle": {
            "name": "柔和呼吸", "intent": "安静在场时的低幅生命感微动",
            "clips": [{"id": "bp_r_idle", "kind": "pose", "name": "柔和呼吸",
                       "return_to_rest": True, "speed": 1.0, "amplitude": 1.0,
                       "frames": [{"pitch": 4.0, "yaw": -4.0, "roll": 0.0, "body_yaw": 0.0,
                                   "left": 14.0, "right": 14.0, "seconds": 0.9},
                                  {"pitch": -2.0, "yaw": 4.0, "roll": 0.0, "body_yaw": 0.0,
                                   "left": 4.0, "right": 4.0, "seconds": 0.9}]}],
            "sounds": [], "notes": "", "tone": "",
        },
    },
    "go2": {
        "listening": {
            "name": "轻幅倾听", "intent": "用户说话时的低幅倾听微动",
            "clips": [{"id": "bp_g_listen", "kind": "pose", "name": "轻幅倾听",
                       "return_to_rest": True, "speed": 1.0, "amplitude": 1.0,
                       "frames": [{"pitch": -5.0, "roll": 0.0, "yaw": 0.0, "seconds": 0.6}]}],
            "sounds": [], "notes": "", "tone": "",
        },
        "thinking": {
            "name": "微侧思考", "intent": "思考回复时的轻幅侧倾",
            "clips": [{"id": "bp_g_think", "kind": "pose", "name": "微侧思考",
                       "return_to_rest": True, "speed": 1.0, "amplitude": 1.0,
                       "frames": [{"pitch": 0.0, "roll": 6.0, "yaw": 4.0, "seconds": 0.65}]}],
            "sounds": [], "notes": "", "tone": "",
        },
        "idle": {
            "name": "缓慢呼吸", "intent": "安静在场时的低幅起伏",
            "clips": [{"id": "bp_g_idle", "kind": "pose", "name": "缓慢呼吸",
                       "return_to_rest": True, "speed": 1.0, "amplitude": 1.0,
                       "frames": [{"pitch": 4.0, "roll": 0.0, "yaw": 0.0, "seconds": 1.0},
                                  {"pitch": -4.0, "roll": 0.0, "yaw": 0.0, "seconds": 1.1}]}],
            "sounds": [], "notes": "", "tone": "",
        },
    },
}


def evaluate_design_for_agent(body, design, hardware=True):
    """Deterministic safety & executability audit for Agent-triggered Studio expressions.

    Separates high-risk / untested / out-of-envelope actions so hardware Agent never sees or
    dispatches unsafe moves, while returning exact reasons for the UI exclusion list.
    """
    plan = design["bodies"][body]
    if not has_content(design, body):
        return {"ok": False, "preview_ok": False, "hardware_ok": False, "high_risk": False,
                "reasons": [f"{NAMES[body]} 这一端尚未编排动作或声音"], "blocked_items": [],
                "seconds": 0.0, "clip_count": 0}
    moving = [clip for clip in plan["clips"] if clip["kind"] != "pause"]
    secs = body_seconds(body, plan)
    cards = {card["id"]: card for card in MOTION_CARDS[body]}
    preview_ok = True
    hardware_ok = True
    high_risk = False
    reasons = []
    blocked_items = []
    for clip in moving:
        if clip["kind"] == "gesture":
            item = GESTURE_IDS[body].get(clip["preset"])
            if item is None:
                preview_ok = hardware_ok = False
                reasons.append(f"未知动作「{clip['preset']}」")
                blocked_items.append({"label": clip["preset"], "preset": clip["preset"],
                                      "kind": "gesture", "risk": "invalid", "risk_label": "未知动作",
                                      "reason": "动作目录中不存在该预设"})
            elif not item.get("agent_allowed", True):
                hardware_ok = False
                risk = item.get("risk", "high_risk")
                if risk == "high_risk":
                    high_risk = True
                risk_label = item.get("risk_label") or ("高风险动作" if risk == "high_risk" else "暂不可自动执行")
                reason = item.get("agent_block_reason") or "不可由 Agent 实机自动触发"
                reasons.append(f"含{risk_label}「{item['label']}」：{reason}")
                blocked_items.append({"label": item["label"], "preset": item["id"],
                                      "kind": "gesture", "risk": risk, "risk_label": risk_label,
                                      "reason": reason})
        elif clip["kind"] == "pose":
            if clip.get("template") in cards:
                maximum = card_hardware_angle(body, cards[clip["template"]])
                if clip["angle"] > maximum:
                    hardware_ok = False
                    reason = f"{clip['angle']:g}° 超出 {NAMES[body]} 实机上限（{maximum}°）"
                    reasons.append(f"「{clip['name']}」{reason}")
                    blocked_items.append({"label": clip["name"], "kind": "pose", "risk": "limit",
                                          "risk_label": "超实机角度", "reason": reason})
            elif body == "go2":
                exceeded = False
                for frame in clip["frames"]:
                    for axis, (low, high) in AXIS_LIMITS[body].items():
                        angle = frame[axis] * clip["amplitude"]
                        if not low <= angle <= high:
                            exceeded = True
                            break
                    if exceeded:
                        break
                if exceeded:
                    hardware_ok = False
                    reason = "缩放后角度超出 Go2 实机安全包络"
                    reasons.append(f"「{clip['name']}」{reason}")
                    blocked_items.append({"label": clip["name"], "kind": "pose", "risk": "limit",
                                          "risk_label": "超实机角度", "reason": reason})
    if len(moving) > AGENT_MAX_CLIPS[body]:
        hardware_ok = False
        reason = f"含 {len(moving)} 段动作，超出 {NAMES[body]} 单次 Agent 实机上限（最多 {AGENT_MAX_CLIPS[body]} 段）"
        reasons.append(reason)
        blocked_items.append({"label": f"{len(moving)} 段动作", "kind": "limit", "risk": "limit",
                              "risk_label": "段数超限", "reason": reason})
    if secs > AGENT_MAX_SECONDS[body]:
        hardware_ok = False
        reason = f"总时长 {secs:g} 秒偏长（Agent 实机上限 {AGENT_MAX_SECONDS[body]:g} 秒）"
        reasons.append(reason)
        blocked_items.append({"label": f"{secs:g} 秒", "kind": "limit", "risk": "limit",
                              "risk_label": "时长偏长", "reason": reason})
    return {
        "ok": hardware_ok if hardware else preview_ok,
        "preview_ok": preview_ok,
        "hardware_ok": hardware_ok,
        "high_risk": high_risk,
        "reasons": list(dict.fromkeys(reasons)),
        "blocked_items": blocked_items,
        "seconds": secs,
        "clip_count": len(moving),
    }


def summary(design, body):
    plan = design["bodies"][body]
    parts = []
    for clip in plan["clips"]:
        if clip["kind"] == "gesture":
            label = GESTURE_IDS[body][clip["preset"]]["label"]
            parts.append(label + (f"×{clip['repeat']}" if clip["repeat"] > 1 else ""))
        elif clip["kind"] == "pause" and "idea" in clip:
            parts.append(f"设想「{clip['idea']}」" if clip["idea"] else "设想")
        elif clip["kind"] == "pause":
            parts.append(f"停顿 {clip['seconds']:g} 秒")
        else:
            parts.append(clip["name"])
    if plan["sounds"]:
        parts.append("声音：" + "、".join(SOUND_IDS[s["sound"]]["label"] for s in plan["sounds"]))
    return " → ".join(parts) if parts else ("仅文字说明" if plan["notes"] or plan.get("tone") else "未编排")


def render_sound(path, sound):
    """A soft tone (48 kHz mono PCM16) with a short attack and exponential release."""
    rate, seconds, tones = 48000, sound["seconds"], sound["tones"]
    piece = seconds / len(tones)
    frames = bytearray()
    for tone in tones:
        count = int(rate * piece)
        if tone <= 0:
            frames += bytes(count * 2)
            continue
        for index in range(count):
            t = index / rate
            attack = min(1.0, t / 0.02)
            release = math.exp(-4.0 * t / piece)
            frames += struct.pack("<h", int(0.32 * 32767 * attack * release * math.sin(2 * math.pi * tone * t)))
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    with wave.open(str(temporary), "wb") as out:
        out.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        out.writeframes(bytes(frames))
    temporary.replace(path)
    return path


class StudioStore:
    """Every saved version of every design, the current team and the run records."""

    def __init__(self, runtime):
        self.root = Path(runtime) / "studio"
        self.designs_file = self.root / "designs.json"
        self.team_file = self.root / "team.json"
        self.runs_file = self.root / "runs.jsonl"
        self.tools_file = self.root / "tools.jsonl"  # AI tool calls and recorded takes
        self.poses_file = self.root / "poses.json"
        self.agent_disabled_file = self.root / "agent-disabled.local.json"
        self.versions = []
        self.poses = {}
        self.agent_disabled = set()
        self.team = {"group": "", "members": []}
        with contextlib.suppress(OSError, ValueError):
            saved = json.loads(self.designs_file.read_text(encoding="utf-8"))
            if isinstance(saved, dict) and isinstance(saved.get("versions"), list):
                self.versions = [item for item in saved["versions"] if isinstance(item, dict) and item.get("id")]
        with contextlib.suppress(OSError, ValueError):
            self.team = clean_team(json.loads(self.team_file.read_text(encoding="utf-8")))
        with contextlib.suppress(OSError, ValueError):
            saved = json.loads(self.poses_file.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                self.poses = {group: items for group, items in saved.items() if isinstance(items, list)}
        with contextlib.suppress(OSError, ValueError):
            saved = json.loads(self.agent_disabled_file.read_text(encoding="utf-8"))
            if isinstance(saved, dict) and isinstance(saved.get("disabled"), list):
                self.agent_disabled = {item for item in saved["disabled"] if isinstance(item, str)}

    def is_agent_enabled(self, design_id):
        return design_id not in self.agent_disabled

    def set_agent_enabled(self, design_id, enabled):
        if type(enabled) is not bool:
            raise ValueError("请明确选择是否允许 Agent 调用该方案")
        if not self.latest(design_id):
            raise ValueError("找不到这个方案")
        if enabled:
            self.agent_disabled.discard(design_id)
        else:
            self.agent_disabled.add(design_id)
        self._write(self.agent_disabled_file, {"disabled": sorted(self.agent_disabled)})
        return enabled

    def _write(self, path, data):
        self.root.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        temporary.replace(path)

    def set_team(self, value):
        team = clean_team(value)
        self._write(self.team_file, team)
        self.team = team
        return team

    def latest(self, design_id):
        found = [item for item in self.versions if item["id"] == design_id]
        return max(found, key=lambda item: item["version"]) if found else None

    def get(self, design_id, version=None):
        if version is None:
            return self.latest(design_id)
        return next((item for item in self.versions if item["id"] == design_id and item["version"] == version), None)

    def group_poses(self):
        return self.poses.get(self.team["group"], [])

    def keep_pose(self, body, clip):
        """A custom pose kept for the current group, on this computer's runtime folder."""
        if not self.team["group"]:
            raise ValueError("请先填写小组代号和参与者编号")
        if body not in BODIES:
            raise ValueError("请选择 Mini 或 Go2")
        pose = _clean_clip(body, {**(clip if isinstance(clip, dict) else {}), "kind": "pose"})
        pose = {**pose, "body": body, "id": uuid.uuid4().hex[:10], "saved_at": utc()}
        items = [item for item in self.group_poses() if not (item["body"] == body and item["name"] == pose["name"])]
        self.poses[self.team["group"]] = [pose, *items][:LIMITS["poses"]]
        self._write(self.poses_file, self.poses)
        return pose

    def drop_pose(self, pose_id):
        items = self.group_poses()
        if not any(item["id"] == pose_id for item in items):
            raise ValueError("找不到这个姿态")
        self.poses[self.team["group"]] = [item for item in items if item["id"] != pose_id]
        self._write(self.poses_file, self.poses)

    def save(self, draft, *, design_id=None, note="", saved_by="participant", change_kind="design"):
        design = clean_design(draft)
        if not design["intent"]:
            raise ValueError("先写下这段表达的触发时刻或想表达的意思")
        if not any(has_content(design, body) or design["bodies"][body]["notes"] or design["bodies"][body]["tone"]
                   for body in BODIES):
            raise ValueError("先为至少一个身体编排动作、声音，或写下说明")
        if change_kind not in CHANGE_KINDS:
            raise ValueError("修改类型无效")
        if not self.team["group"]:
            raise ValueError("请先填写小组代号和参与者编号")
        if saved_by not in ("participant", "researcher"):
            raise ValueError("保存来源无效")
        note = _text(note, 200, "修改说明")
        previous = self.latest(design_id) if design_id else None
        if design_id and previous is None:
            raise ValueError("找不到要更新的方案，请另存为新方案")
        record = {**design,
                  "id": previous["id"] if previous else "d" + uuid.uuid4().hex[:9],
                  "version": previous["version"] + 1 if previous else 1,
                  "name": design["name"] or (previous["name"] if previous else "") or design["intent"][:20],
                  "group": previous["group"] if previous else self.team["group"],
                  "owners": previous["owners"] if previous else list(self.team["members"]),
                  "saved_at": utc(), "saved_by": saved_by, "change_note": note,
                  "change_kind": change_kind if previous else "design", "archived": False}
        self.versions.append(record)
        self._write(self.designs_file, {"schema": 1, "versions": self.versions})
        return record

    def archive(self, design_id):
        if not self.latest(design_id):
            raise ValueError("找不到这个方案")
        for item in self.versions:
            if item["id"] == design_id:
                item["archived"] = True
        self._write(self.designs_file, {"schema": 1, "versions": self.versions})

    def library(self):
        ids = list(dict.fromkeys(item["id"] for item in self.versions))
        result = []
        for design_id in ids:
            latest = self.latest(design_id)
            if latest.get("archived"):
                continue
            history = sorted((item for item in self.versions if item["id"] == design_id), key=lambda i: i["version"])
            result.append({**latest,
                           "agent_enabled": self.is_agent_enabled(design_id),
                           "agent_check": {body: evaluate_design_for_agent(body, latest, hardware=True)
                                           for body in BODIES},
                           "history": [{"version": i["version"], "saved_at": i["saved_at"],
                                        "saved_by": i["saved_by"], "change_note": i["change_note"],
                                        "change_kind": i.get("change_kind", "design")}
                                       for i in history]})
        return sorted(result, key=lambda item: item["saved_at"], reverse=True)

    def record_run(self, record):
        self.root.mkdir(parents=True, exist_ok=True)
        with self.runs_file.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")

    def record_tool(self, record):
        self.root.mkdir(parents=True, exist_ok=True)
        with self.tools_file.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")

    def tool_events(self):
        rows = []
        with contextlib.suppress(OSError):
            for line in self.tools_file.read_text(encoding="utf-8").splitlines():
                with contextlib.suppress(ValueError):
                    rows.append(json.loads(line))
        return rows

    def runs(self):
        rows = []
        with contextlib.suppress(OSError):
            for line in self.runs_file.read_text(encoding="utf-8").splitlines():
                with contextlib.suppress(ValueError):
                    rows.append(json.loads(line))
        return rows

    def export_json(self):
        return json.dumps({"schema": 1, "exported_at": utc(), "team": self.team,
                           "designs": self.versions, "runs": self.runs(),
                           "tool_events": self.tool_events()}, ensure_ascii=False, indent=1)

    def export_csv(self):
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(["类型", "小组", "参与者", "方案ID", "版本", "方案名称", "触发/表达意图", "Mini", "Mini 说明",
                         "Go2", "Go2 说明", "保存/开始时间", "保存者/执行方式", "修改说明/结果", "触发时的对话",
                         "修改类型", "Mini 语气", "Go2 语气", "联系、差异与理由", "备选方案", "从第几段开始"])
        safe = lambda value: "'" + value if isinstance(value, str) and value.startswith(("=", "+", "-", "@")) else value
        for item in sorted(self.versions, key=lambda i: (i["id"], i["version"])):
            writer.writerow([safe(v) for v in ("方案版本", item["group"], " ".join(item["owners"]), item["id"],
                             item["version"], item["name"], item["intent"], summary(item, "reachy"),
                             item["bodies"]["reachy"]["notes"], summary(item, "go2"), item["bodies"]["go2"]["notes"],
                             item["saved_at"], item["saved_by"], item["change_note"], "",
                             CHANGE_KINDS.get(item.get("change_kind", "design"), ""),
                             item["bodies"]["reachy"].get("tone", ""), item["bodies"]["go2"].get("tone", ""),
                             item.get("continuity", ""), item.get("alternatives", ""), "")])
        for run in self.runs():
            writer.writerow([safe(v) for v in ("演绎记录", run.get("group", ""), " ".join(run.get("owners", [])),
                             run.get("design_id", ""), run.get("version", ""), run.get("name", ""),
                             run.get("intent", ""), run.get("summary", "") if run.get("body") == "reachy" else "",
                             "", run.get("summary", "") if run.get("body") == "go2" else "", "",
                             run.get("started_at", ""), run.get("mode", ""), run.get("status", ""),
                             run.get("trigger_text", ""), "",
                             run.get("tone", "") if run.get("body") == "reachy" else "",
                             run.get("tone", "") if run.get("body") == "go2" else "", "", "",
                             (run.get("from_clip") or 0) + 1)])
        return "﻿" + out.getvalue()


def catalog():
    return {"gestures": GESTURES,
            "gesture_categories": {"reachy": MINI_CATEGORIES, "go2": GO2_CATEGORIES},
            "recommended": {"reachy": list(MINI_RECOMMENDED), "go2": list(GO2_RECOMMENDED)},
            "axes": {body: [{"key": k, "label": label, "min": low, "max": high}
                            for k, label, low, high in axes]
                     for body, axes in POSE_AXES.items()},
            "go2_pose_templates": [
                {**item, "frames": [clean_frame("go2", frame) for frame in item["frames"]]}
                for item in GO2_POSE_TEMPLATES
            ],
            "motion_cards": {body: [{**card, "hardware_max_angle": card_hardware_angle(body, card)}
                                    for card in cards] for body, cards in MOTION_CARDS.items()},
            "card_angle": CARD_ANGLE, "card_speed": CARD_SPEED,
            "sounds": [{k: v for k, v in item.items() if k != "tones"} for item in SOUNDS],
            "limits": {key: value for key, value in LIMITS.items() if key in ("clips", "sounds", "frames",
                                                                                "repeat", "pause", "frame",
                                                                                "speed", "amplitude",
                                                                                "go2_robot_clips", "tone",
                                                                                "reasons", "key_note",
                                                                                "idea", "sound_at")},
            "change_kinds": CHANGE_KINDS,
            "moments": DESIGN_MOMENTS,
            "autonomy_levels": list(AUTONOMY_LEVELS),
            "rest_seconds": REST_SECONDS}


class Studio:
    """Runs one body's part of a design: on screen (logged only) or on the robot (via MotionRunner)."""

    def __init__(self, controller, motion, runtime):
        self.controller, self.motion = controller, motion
        self.store = StudioStore(runtime)
        self.sound_root = Path(runtime) / "studio" / "sounds"
        self.run = None          # the robot run in progress or last finished
        self.screen = {}         # screen previews in progress, by run id
        self.autonomy_level = "manual"
        self.proactive_seconds = 25
        self.agent_last_at = {"reachy": 0.0, "go2": 0.0}
        self.presence_last_at = {"reachy": 0.0, "go2": 0.0}
        self.presence_rr = {}
        self.agent_last_run = None
        self.companion_state = {"last_expression": None, "last_body": None, "proactive_count": 0}
        self.ai_enabled = True   # researchers can switch the 编排设计 AI tools off

    @property
    def agent_mode(self):
        return self.autonomy_level != "manual"

    @agent_mode.setter
    def agent_mode(self, enabled):
        if enabled:
            if self.autonomy_level == "manual":
                self.autonomy_level = "reactive"
        else:
            self.autonomy_level = "manual"

    def set_agent_mode(self, enabled=None, *, level=None, proactive_seconds=None, actor="researcher"):
        if level is not None:
            if level not in AUTONOMY_LEVELS:
                raise ValueError("自主档位只能是 manual / reactive / presence / proactive")
            target = level
        elif enabled is not None:
            if type(enabled) is not bool:
                raise ValueError("请明确选择是否开启 Agent 自主表达")
            target = ("reactive" if self.autonomy_level == "manual" else self.autonomy_level) if enabled else "manual"
        else:
            target = self.autonomy_level
        if target != "manual" and actor != "researcher":
            if any(not self.controller.simulation(body) for body in BODIES):
                raise ValueError("当前有身体处于机器人实机模式，请由研究人员开启 Agent 自主表达")
        if proactive_seconds is not None:
            if type(proactive_seconds) not in (int, float) or isinstance(proactive_seconds, bool):
                raise ValueError("主动陪伴沉默秒数无效")
            low, high = PROACTIVE_BOUNDS
            if not low <= proactive_seconds <= high:
                raise ValueError(f"主动陪伴沉默秒数需在 {low}–{high} 秒之间")
            self.proactive_seconds = int(round(proactive_seconds))
        self.autonomy_level = target
        self._emit("studio_agent_mode", enabled=self.agent_mode, level=target,
                   proactive_seconds=self.proactive_seconds, actor=actor)
        return self.agent_mode

    def agent_catalog(self, body=None):
        """Partition the active library into Agent-eligible vs excluded expressions for ``body``."""
        body = body or self.controller.body or "reachy"
        if body not in BODIES:
            body = "reachy"
        hardware = not self.controller.simulation(body)
        group = self.store.team.get("group") or ""
        items = self.store.library()
        scoped = [item for item in items if not group or item.get("group") == group]
        eligible, excluded = [], []
        for item in scoped:
            enabled = item.get("agent_enabled", True)
            moment = item.get("moment") if item.get("moment") in DESIGN_MOMENTS else "reply"
            check = evaluate_design_for_agent(body, item, hardware=hardware)
            if enabled and check["ok"]:
                eligible.append({
                    "id": item["id"],
                    "version": item["version"],
                    "name": item["name"],
                    "intent": item["intent"],
                    "moment": moment,
                    "summary": summary(item, body),
                    "seconds": check["seconds"],
                    "tone": item["bodies"][body].get("tone", ""),
                    "high_risk": check["high_risk"],
                    "hardware_ok": check["hardware_ok"],
                    "preview_only": not check["hardware_ok"],
                    "reasons": check["reasons"],
                })
            else:
                reasons = ([] if enabled else ["已在作品库关闭 Agent 调用"]) + list(check["reasons"])
                excluded.append({
                    "id": item["id"],
                    "version": item["version"],
                    "name": item["name"],
                    "intent": item["intent"],
                    "moment": moment,
                    "summary": summary(item, body),
                    "disabled_by_user": not enabled,
                    "high_risk": check["high_risk"],
                    "hardware_ok": check["hardware_ok"],
                    "preview_ok": check["preview_ok"],
                    "reasons": list(dict.fromkeys(reasons)),
                    "blocked_items": check["blocked_items"],
                })
        blocked_actions = [
            {
                "id": g["id"], "label": g["label"], "category": g["category"],
                "risk": g.get("risk", "high_risk"), "risk_label": g.get("risk_label", ""),
                "reason": g.get("agent_block_reason", ""),
            }
            for g in GESTURES[body] if not g.get("agent_allowed", True)
        ]
        by_moment = {m: sum(1 for e in eligible if e["moment"] == m) for m in DESIGN_MOMENTS}
        return {"body": body, "hardware": hardware, "group": group,
                "eligible": eligible, "excluded": excluded, "blocked_actions": blocked_actions,
                "by_moment": by_moment}

    async def run_autonomous_presence(self, body, moment, *, enforce_cooldown=True):
        """Execute an L1 autonomous presence cue (listening / thinking / idle).

        Prefers user-authored designs tagged with that moment (still passing full safety audit);
        otherwise uses the built-in ultra-gentle verified-envelope micro-pose for that body.
        """
        if self.autonomy_level not in ("presence", "proactive"):
            return None
        if body not in BODIES or moment not in ("listening", "thinking", "idle"):
            return None
        now = time.monotonic()
        if enforce_cooldown:
            if now - self.presence_last_at[body] < PRESENCE_COOLDOWN[body]:
                return None
            if now - self.agent_last_at[body] < AGENT_COOLDOWN[body]:
                return None
        hardware = not self.controller.simulation(body)
        if hardware:
            if self.controller.body != body or not self.controller.bodies.ready(body):
                return None
            if self.motion.task and not self.motion.task.done():
                return None
            if body == "go2" and self.motion.go2_waiting:
                return None
        # Prefer safe user-authored designs tagged for this autonomous moment
        rep = self.agent_catalog(body)
        authored = [e for e in rep["eligible"] if e["moment"] == moment]
        source = f"builtin_{moment}"
        design_id, version = "", ""
        if authored:
            rr_key = (body, moment)
            idx = self.presence_rr.get(rr_key, 0) % len(authored)
            self.presence_rr[rr_key] = idx + 1
            chosen = authored[idx]
            design = self.store.latest(chosen["id"])
            if design is not None and evaluate_design_for_agent(body, design, hardware=hardware)["ok"]:
                design_id, version = design["id"], design["version"]
                source = f"authored_{moment}"
            else:
                design = None
        else:
            design = None
        if design is None:
            preset_plan = BUILTIN_PRESENCE[body][moment]
            other_body = "go2" if body == "reachy" else "reachy"
            design = {
                "id": "", "version": "", "name": preset_plan["name"], "intent": preset_plan["intent"],
                "moment": moment, "continuity": "", "alternatives": "",
                "bodies": {
                    body: {k: preset_plan[k] for k in ("clips", "sounds", "notes", "tone")},
                    other_body: {"clips": [], "sounds": [], "notes": "", "tone": ""},
                },
            }
        plan = design["bodies"][body]
        sum_text = summary(design, body)
        self.presence_last_at[body] = now
        if not hardware:
            run_id = uuid.uuid4().hex[:12]
            self.agent_last_run = {
                "run_id": run_id, "body": body, "design_id": design_id, "version": version,
                "name": design["name"], "intent": design["intent"], "kind": moment,
                "summary": sum_text, "mode": "screen", "status": "completed",
                "started_at": utc(), "error": None,
            }
            self._emit("studio_autonomous_presence", run_id=run_id, target_body=body,
                       moment=moment, source=source, design_id=design_id, mode="screen")
            return {"run_id": run_id, "mode": "screen", "body": body, "kind": moment,
                    "source": source, "design": design, "summary": sum_text}
        plan = self.robot_check(body, design)
        if body == "reachy":
            self.motion.armed = True
        run_id = uuid.uuid4().hex[:12]
        record = self._record(design, design_id or None, version or None, body, "robot",
                              f"[自主在场·{DESIGN_MOMENTS[moment]}]", "agent", 0)
        record["run_id"] = run_id
        record["auto_permitted"] = True
        record["source"] = source
        self.run = record
        self.agent_last_run = {
            "run_id": run_id, "body": body, "design_id": design_id, "version": version,
            "name": design["name"], "intent": design["intent"], "kind": moment,
            "summary": sum_text, "mode": "robot", "status": "running",
            "started_at": record["started_at"], "error": None,
        }
        self._emit("studio_autonomous_presence", run_id=run_id, target_body=body,
                   moment=moment, source=source, design_id=design_id, mode="robot")
        try:
            await self.motion.start_studio(body, plan, run_id, self._finish_robot, self._play_sound)
        except Exception as exc:
            err = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            self._finish(record, "refused", err)
            if self.agent_last_run and self.agent_last_run["run_id"] == run_id:
                self.agent_last_run["status"] = "refused"
                self.agent_last_run["error"] = err
            return None
        return {"run_id": run_id, "mode": "robot", "body": body, "kind": moment,
                "source": source, "design": design, "summary": sum_text}

    async def run_agent_expression(self, body, design_id, trigger_text="", *, enforce_cooldown=True):
        """Dispatch one user-designed Studio expression chosen by the single-model Realtime Agent."""
        if not self.agent_mode:
            raise ValueError("Agent 自主表达模式未开启")
        if body not in BODIES:
            raise ValueError("请选择 Mini 或 Go2")
        design = self.store.latest(design_id)
        if design is None or design.get("archived"):
            raise ValueError("找不到这个作品库方案")
        if not self.store.is_agent_enabled(design["id"]):
            raise ValueError(f"方案「{design['name']}」已在作品库关闭 Agent 调用")
        hardware = not self.controller.simulation(body)
        check = evaluate_design_for_agent(body, design, hardware=hardware)
        if not check["ok"]:
            raise ValueError("；".join(check["reasons"]) or "该方案不可由 Agent 执行")
        now = time.monotonic()
        if enforce_cooldown and now - self.agent_last_at[body] < AGENT_COOLDOWN[body]:
            raise ValueError(f"{NAMES[body]} 动作冷却中，本轮仅语音")
        clean_trigger = trigger_text.strip()[:300] if isinstance(trigger_text, str) else ""
        if not hardware:
            record = self._record(design, design["id"], design["version"], body, "screen", clean_trigger, "agent", 0)
            self._finish(record, "completed")
            self.agent_last_at[body] = now
            self.companion_state["last_expression"] = design["name"]
            self.companion_state["last_body"] = body
            self.agent_last_run = {
                "run_id": record["run_id"], "body": body, "design_id": design["id"],
                "version": design["version"], "name": design["name"], "intent": design["intent"],
                "kind": design.get("moment", "reply"),
                "summary": record["summary"], "mode": "screen", "status": "completed",
                "started_at": record["started_at"], "error": None,
            }
            self._emit("studio_agent_expression", run_id=record["run_id"], target_body=body,
                       design_id=design["id"], version=design["version"], mode="screen", status="completed")
            return {"run_id": record["run_id"], "mode": "screen", "body": body,
                    "design": design, "summary": record["summary"]}
        # Hardware execution: run full robot_check + deterministic safety double-check.
        plan = self.robot_check(body, design)
        if self.motion.task and not self.motion.task.done():
            raise ValueError("上一段动作还在执行，本轮仅语音")
        if body == "go2" and self.motion.go2_waiting:
            raise ValueError("上一个 Go2 动作结果待确认，暂停 Agent 触发")
        if body == "reachy":
            self.motion.armed = True
        record = self._record(design, design["id"], design["version"], body, "robot", clean_trigger, "agent", 0)
        record["auto_permitted"] = True
        record["source"] = "realtime_tool"
        self.run = record
        self.agent_last_at[body] = now
        self.companion_state["last_expression"] = design["name"]
        self.companion_state["last_body"] = body
        self.agent_last_run = {
            "run_id": record["run_id"], "body": body, "design_id": design["id"],
            "version": design["version"], "name": design["name"], "intent": design["intent"],
            "kind": design.get("moment", "reply"),
            "summary": record["summary"], "mode": "robot", "status": "running",
            "started_at": record["started_at"], "error": None,
        }
        self._emit("studio_run_started", run_id=record["run_id"], design_id=record["design_id"],
                   version=record["version"], target_body=body, mode="robot", actor="agent",
                   auto_permitted=True, clips=len(plan["clips"]), sounds=len(plan["sounds"]),
                   from_clip=0, trigger_characters=len(record["trigger_text"]))
        self._emit("studio_agent_expression", run_id=record["run_id"], target_body=body,
                   design_id=design["id"], version=design["version"], mode="robot", status="running")
        try:
            await self.motion.start_studio(body, plan, record["run_id"], self._finish_robot, self._play_sound)
        except Exception as exc:
            err = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            self._finish(record, "refused", err)
            if self.agent_last_run and self.agent_last_run["run_id"] == record["run_id"]:
                self.agent_last_run["status"] = "refused"
                self.agent_last_run["error"] = err
            raise
        return {"run_id": record["run_id"], "mode": "robot", "body": body,
                "design": design, "summary": record["summary"]}

    def sound_path(self, sound_id):
        sound = SOUND_IDS.get(sound_id)
        if sound is None:
            raise ValueError("没有这个声音")
        path = self.sound_root / (sound_id + ".wav")
        if not path.exists():
            render_sound(path, sound)
        return path

    def _resolve(self, data):
        """The plan to run: a saved version (by id) or the unsaved draft, kept verbatim in the log."""
        if data.get("design_id"):
            version = data.get("version")
            if version is not None and type(version) is not int:
                raise ValueError("版本无效")
            saved = self.store.get(data["design_id"], version)
            if saved is None:
                raise ValueError("找不到这个方案版本")
            return saved, saved["id"], saved["version"]
        return clean_design(data.get("design")), None, None

    def _record(self, design, design_id, version, body, mode, trigger_text, actor, start=0):
        team = self.store.team
        return {"run_id": uuid.uuid4().hex[:12], "design_id": design_id or "", "version": version or "",
                "draft": design_id is None, "name": design.get("name", ""), "intent": design.get("intent", ""),
                "group": team["group"], "owners": list(team["members"]), "body": body, "mode": mode,
                "actor": actor, "trigger_text": trigger_text, "summary": summary(design, body),
                "notes": design["bodies"][body]["notes"], "tone": design["bodies"][body].get("tone", ""),
                "from_clip": start, "plan": design["bodies"][body],
                "session_id": self.controller.memory.session_id, "started_at": utc(), "status": "running"}

    def _emit(self, event, **fields):
        with contextlib.suppress(RuntimeError):
            self.controller.emit(event, **fields)

    def _finish(self, record, status, error=None):
        record.update(status=status, ended_at=utc(), error=error)
        with contextlib.suppress(OSError):
            self.store.record_run({k: v for k, v in record.items()})
        self._emit("studio_run_ended", run_id=record["run_id"], design_id=record["design_id"],
                   version=record["version"], target_body=record["body"], mode=record["mode"], status=status,
                   error=error)

    def set_rehearsal(self, data):
        """Start or end rehearsing a design in the conversation. Its scenario intent
        (触发时刻 / 表达意图) and per-body notes & tone are handed to the model as context,
        while the model still writes every line naturally from the dialogue."""
        if data.get("active") is not True:
            previous, self.controller.expression = self.controller.expression, None
            if previous:
                self._emit("studio_rehearsal_ended", design_id=previous["design_id"], version=previous["version"])
            return None
        design, design_id, version = self._resolve(data)
        intent = design.get("intent", "")
        notes = {body: design["bodies"][body].get("notes", "") for body in BODIES}
        tones = {body: design["bodies"][body].get("tone", "") for body in BODIES}
        self.controller.expression = {
            "design_id": design_id or "", "version": version or "",
            "name": design.get("name", ""), "intent": intent,
            "notes": notes, "tones": tones,
        }
        self._emit("studio_rehearsal_started", design_id=design_id or "", version=version or "",
                   draft=design_id is None, intent=intent, notes=notes, tones=tones)
        return self.controller.expression

    @staticmethod
    def _trigger(data):
        text = data.get("trigger_text", "")
        return text.strip()[:300] if isinstance(text, str) else ""

    # ---------- on screen ----------
    def screen_event(self, data):
        """Screen previews run in the browser; the server only keeps the research record."""
        phase = data.get("phase")
        body = data.get("body")
        if body not in BODIES or phase not in ("started", "completed", "stopped"):
            raise ValueError("预览记录无效")
        actor = data.get("actor") if data.get("actor") in ("participant", "researcher") else "participant"
        if phase == "started":
            design, design_id, version = self._resolve(data)
            design, start = from_clip(design, body, data.get("from_clip"))
            record = self._record(design, design_id, version, body, "screen", self._trigger(data), actor, start)
            self.screen[record["run_id"]] = record
            self._emit("studio_run_started", run_id=record["run_id"], design_id=record["design_id"],
                       version=record["version"], target_body=body, mode="screen", actor=actor,
                       trigger_characters=len(record["trigger_text"]))
            return {"run_id": record["run_id"]}
        record = self.screen.pop(data.get("run_id"), None)
        if record is None:
            raise ValueError("找不到这次预览")
        self._finish(record, phase)
        return {"run_id": record["run_id"]}

    # ---------- AI tools and recorded takes (research record) ----------
    def set_ai(self, enabled, actor):
        if actor != "researcher":
            raise ValueError("只有研究人员可以开关 AI 工具")
        if type(enabled) is not bool:
            raise ValueError("请明确选择是否开启 AI 工具")
        self.ai_enabled = enabled
        self._emit("studio_ai_toggle", enabled=enabled, actor=actor)
        return enabled

    def _ai_ready(self):
        if not self.ai_enabled:
            raise ValueError("研究人员已关闭 AI 工具")
        providers = getattr(self.controller, "providers", None)
        if providers is None or not hasattr(providers, "studio_json"):
            raise ValueError("AI 工具不可用")
        return providers

    def _ai_record(self, tool, actor, body, prompt, output, model="", request="", error=""):
        record = {"type": "ai_call", "tool": tool, "at": utc(), "actor": actor, "body": body,
                  "group": self.store.team.get("group", ""), "input": prompt, "output": output,
                  "model": model, "provider_request_id": request, "error": error}
        self.store.record_tool(record)
        self._emit("studio_ai_call", tool=tool, target_body=body, actor=actor, ok=not error,
                   input_characters=len(json.dumps(prompt, ensure_ascii=False)))

    async def ai_describe(self, data, actor):
        """A sentence → draft keyframes for one body. Only a tool: no judgement, no recommendation."""
        providers = self._ai_ready()
        body = data.get("body")
        if body not in BODIES:
            raise ValueError("身体无效")
        text = _text(data.get("text"), 120, "动作描述", required=True)
        axes = [{"key": k, "meaning": label, "min": low, "max": high} for k, label, low, high in POSE_AXES[body]]
        system = ("你是动作编辑器里的转换工具，只把参与者的一句话描述翻译成机器人关键姿态。"
                  "不评价、不建议、不补充参与者没有说的意图；描述含糊时按字面做最朴素的版本。"
                  f"机器人是 {NAMES[body]}，可用轴（角度，正值是含义里的第一个方向）：{json.dumps(axes, ensure_ascii=False)}。"
                  f"只输出 json：{{\"frames\":[{{轴:角度,...,\"seconds\":到达用时}}]}}，1–{LIMITS['frames']} 个姿态，"
                  f"seconds 在 {LIMITS['frame'][0]}–{LIMITS['frame'][1]} 之间，未提到的轴写 0。")
        prompt = {"text": text}
        try:
            result, request, model = await providers.studio_json(system, text)
            raw = result.get("frames")
            if not isinstance(raw, list) or not raw:
                raise ValueError("AI 没有给出姿态，请换一种说法")
            frames = []
            for frame in raw[:LIMITS["frames"]]:
                if not isinstance(frame, dict):
                    continue
                pose = {}
                for key, (low, high) in AXIS_LIMITS[body].items():
                    value = frame.get(key, 0)
                    value = float(value) if type(value) in (int, float) and math.isfinite(value) else 0.0
                    pose[key] = round(min(high, max(low, value)), 1)
                seconds = frame.get("seconds", 0.8)
                seconds = float(seconds) if type(seconds) in (int, float) and math.isfinite(seconds) else 0.8
                pose["seconds"] = round(min(LIMITS["frame"][1], max(LIMITS["frame"][0], seconds)), 2)
                frames.append(pose)
            if not frames:
                raise ValueError("AI 没有给出姿态，请换一种说法")
        except Exception as exc:
            self._ai_record("describe", actor, body, prompt, None, error=str(exc)[:200])
            raise ValueError(str(exc) if isinstance(exc, ValueError) else "AI 草稿生成失败：" + str(exc)[:120]) from None
        self._ai_record("describe", actor, body, prompt, frames, model, request)
        return {"frames": frames}

    async def ai_ask(self, data, actor):
        """Two open questions about a draft that has both bodies. Never recommends or evaluates."""
        providers = self._ai_ready()
        design = clean_design(data.get("design"))
        if not all(design["bodies"][body]["clips"] for body in BODIES):
            raise ValueError("两个身体都有草稿后才能提问")
        outline = {"intent": design["intent"], "moment": DESIGN_MOMENTS.get(design.get("moment"), ""),
                   **{NAMES[body]: summary(design, body) for body in BODIES}}
        system = ("你在共同设计工作坊里只负责提开放问题，帮参与者自己想清楚。"
                  "绝不推荐动作、不评价好坏、不暗示正确答案、不提出新方案。"
                  "问题要短（每个不超过50字），针对两个身体之间的关系、时机或对方可能的感受。"
                  "只输出 json：{\"questions\":[\"…\",\"…\"]}，正好两个问题。")
        user = json.dumps(outline, ensure_ascii=False)
        try:
            result, request, model = await providers.studio_json(system, user, max_tokens=300)
            questions = [q.strip()[:80] for q in result.get("questions", []) if isinstance(q, str) and q.strip()][:2]
            if not questions:
                raise ValueError("AI 没有给出问题，请重试")
        except Exception as exc:
            self._ai_record("ask", actor, None, outline, None, error=str(exc)[:200])
            raise ValueError(str(exc) if isinstance(exc, ValueError) else "AI 提问失败：" + str(exc)[:120]) from None
        self._ai_record("ask", actor, None, outline, questions, model, request)
        return {"questions": questions}

    def log_take(self, data, actor):
        """A recorded take from the controller: raw ~25 Hz trace plus the simplified keyframes."""
        body = data.get("body")
        if body not in BODIES:
            raise ValueError("身体无效")
        trace = data.get("trace")
        if not isinstance(trace, list) or len(trace) > TAKE_SAMPLES:
            raise ValueError("录制太长（最多 30 秒）")
        keys = AXIS_LIMITS[body]
        samples = [{k: round(min(hi, max(lo, float(p.get(k, 0)))), 1) for k, (lo, hi) in keys.items()
                    if type(p.get(k, 0)) in (int, float) and math.isfinite(p.get(k, 0))}
                   for p in trace if isinstance(p, dict)]
        frames = data.get("frames") if isinstance(data.get("frames"), list) else []
        record = {"type": "take", "at": utc(), "actor": actor, "body": body,
                  "group": self.store.team.get("group", ""), "take_id": _clip_id(data.get("take_id")),
                  "clip_id": _clip_id(data.get("clip_id")), "hz": 25,
                  "seconds": round(_number(data.get("seconds", 0), 0, 60, "录制时长"), 2),
                  "trace": samples, "frames": [clean_frame(body, f) for f in frames[:LIMITS["frames"]]],
                  "used": data.get("used") is True}
        self.store.record_tool(record)
        self._emit("studio_take", target_body=body, take_id=record["take_id"], samples=len(samples),
                   used=record["used"], actor=actor)
        return {"take_id": record["take_id"]}

    def use_take(self, data, actor):
        take_id = _clip_id(data.get("take_id"))
        self.store.record_tool({"type": "take_used", "at": utc(), "actor": actor, "take_id": take_id,
                               "clip_id": _clip_id(data.get("clip_id")), "body": data.get("body") if data.get("body") in BODIES else None})
        self._emit("studio_take_used", take_id=take_id, actor=actor)
        return {"take_id": take_id}

    # ---------- on the robot ----------
    def robot_check(self, body, design):
        """Everything that must hold before a robot run; raises with the reason otherwise."""
        c = self.controller
        if c.simulation(body):
            raise ValueError(f"{NAMES[body]} 当前是电脑排练／模拟：请研究人员在“设置与记录”把 {NAMES[body]} 设为机器人机身，或用屏幕预览")
        if c.body != body:
            raise ValueError(f"先切换到 {NAMES[body]}，再让它执行")
        if not c.bodies.ready(body):
            raise ValueError(f"{NAMES[body]} 未连接")
        plan = design["bodies"][body]
        if not has_content(design, body):
            raise ValueError(f"{NAMES[body]} 这一端还没有动作或声音")
        moving = [clip for clip in plan["clips"] if clip["kind"] != "pause"]
        cards = {card["id"]: card for card in MOTION_CARDS[body]}
        for clip in moving:
            if clip.get("template") in cards:
                maximum = card_hardware_angle(body, cards[clip["template"]])
                if clip["angle"] > maximum:
                    raise ValueError(f"{clip['name']} 的 {clip['angle']:g}° 只可预览，{NAMES[body]} 实机上限为 {maximum}°")
        if body == "go2":
            if len(moving) > LIMITS["go2_robot_clips"]:
                raise ValueError(f"Go2 一次实机执行最多 {LIMITS['go2_robot_clips']} 个动作片段，请拆成更短的表达")
            motion = getattr(self, "motion", None)
            for clip in moving:
                if clip["kind"] == "gesture" and GO2_PRESETS.get(clip["preset"], {}).get("mapping") == "move":
                    if motion is not None and not getattr(motion, "go2_move_allowed", False):
                        raise ValueError("微步移动需先确认场地空旷并在动作库打开「允许 Go2 微步位移」开关")
                if clip["kind"] != "pose":
                    continue
                for frame in clip["frames"]:
                    for axis, (low, high) in AXIS_LIMITS[body].items():
                        angle = frame[axis] * clip["amplitude"]
                        if not low <= angle <= high:
                            raise ValueError(f"{clip['name']} 的实机角度超出范围，请减小姿态角度或整体幅度")
        return plan

    async def start_robot(self, data, *, actor="researcher"):
        body = data.get("body")
        if body not in BODIES:
            raise ValueError("请选择 Mini 或 Go2")
        design, design_id, version = self._resolve(data)
        design, start = from_clip(design, body, data.get("from_clip"))
        plan = self.robot_check(body, design)
        if self.motion.task and not self.motion.task.done():
            raise ValueError("上一段动作还在执行，请等它结束或先停止")
        permit = data.get("permit")
        auto_permitted = bool(self.motion.auto_permit and permit is not True)
        if permit is not True and not self.motion.auto_permit:
            raise ValueError("实机执行需要研究人员先确认现场安全")
        record = self._record(design, design_id, version, body, "robot", self._trigger(data), actor, start)
        record["auto_permitted"] = auto_permitted
        self.run = record
        self._emit("studio_run_started", run_id=record["run_id"], design_id=record["design_id"],
                   version=record["version"], target_body=body, mode="robot", actor=actor,
                   auto_permitted=auto_permitted,
                   clips=len(plan["clips"]), sounds=len(plan["sounds"]), from_clip=start,
                   trigger_characters=len(record["trigger_text"]))
        try:
            await self.motion.start_studio(body, plan, record["run_id"], self._finish_robot, self._play_sound)
        except Exception as exc:
            self._finish(record, "refused", str(exc) if isinstance(exc, ValueError) else type(exc).__name__)
            raise
        return {"run_id": record["run_id"]}

    def _finish_robot(self, run_id, status, error=None):
        record = self.run
        if record and record["run_id"] == run_id and record["status"] == "running":
            self._finish(record, status, error)
        if self.agent_last_run and self.agent_last_run["run_id"] == run_id:
            self.agent_last_run["status"] = status
            self.agent_last_run["error"] = error

    async def _play_sound(self, body, sound_id, run_id):
        """Play one short sound on the body speaker; skipped (and logged) when it is busy."""
        path = self.sound_path(sound_id)
        request = run_id + "-" + uuid.uuid4().hex[:6]
        try:
            await self.controller.bodies.play(body, path, request)
            self._emit("studio_sound_played", run_id=run_id, target_body=body, sound=sound_id)
        except ValueError as exc:
            self._emit("studio_sound_skipped", run_id=run_id, target_body=body, sound=sound_id, reason=str(exc)[:120])

    def snapshot(self):
        run = self.run
        motion = self.motion
        running = bool(run and run["status"] == "running")
        current_body = self.controller.body or "reachy"
        return {"catalog": catalog(), "team": self.store.team, "library": self.store.library(),
                "poses": self.store.group_poses(), "rehearsal": self.controller.expression,
                "ai": {"enabled": self.ai_enabled},
                "agent": {
                    "mode": self.agent_mode,
                    "level": self.autonomy_level,
                    "proactive_seconds": self.proactive_seconds,
                    "companion_state": dict(self.companion_state),
                    "repertoire": self.agent_catalog(current_body),
                    "by_body": {body: self.agent_catalog(body) for body in BODIES},
                    "last_run": self.agent_last_run,
                },
                "run": ({k: run.get(k) for k in ("run_id", "design_id", "version", "body", "mode", "status", "error",
                                                "name", "started_at")}
                        | {"step": motion.step if running else None, "clips": len(run["plan"]["clips"])}
                        if run else None),
                "robot": {"output_mode": self.controller.output_mode(),
                          "body_modes": self.controller.body_modes(),
                          "auto_permit": motion.auto_permit,
                          "go2_move_allowed": getattr(motion, "go2_move_allowed", False),
                          "current_body": self.controller.body, "session": bool(self.controller.logfile),
                          "ready": {body: bool(self.controller.bodies.ready(body)) for body in BODIES},
                          "mini_armed": motion.armed, "control": motion.control,
                          "go2_waiting": motion.go2_waiting, "busy": bool(motion.task and not motion.task.done())}}
