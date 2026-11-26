"""Metadata for the two Pollen Robotics Reachy Mini recording libraries."""
import json
from pathlib import Path


_MANIFEST = json.loads(Path(__file__).with_name("mini_actions.json").read_text(encoding="utf-8"))
MINI_LIBRARIES = _MANIFEST["sources"]
MINI_CATEGORIES = _MANIFEST["categories"]
MINI_DEFAULTS = (
    "furious1", "dance1", "lonely1", "cheerful1", "sleep1", "head_tilt_roll", "simple_nod",
)
# Curated 12-action starter set spanning all 6 kinematic groups with neutral behavior names.
MINI_RECOMMENDED = (
    "simple_nod",
    "head_tilt_roll",
    "cheerful1",
    "dance1",
    "yeah_nod",
    "uh_huh_tilt",
    "no1",
    "side_glance_flick",
    "chin_lead",
    "neck_recoil",
    "serenity1",
    "surprised1",
)
_DEFAULT_ICONS = dict(zip(MINI_DEFAULTS, ("🤬", "💃", "🥺", "😊", "💤", "🔃", "😌")))
_LIBRARY_DETAILS = {"emotions": ("🙂", "表情"), "dances": ("🎵", "动作/舞蹈")}
MINI_ACTIONS = {
    key: _MANIFEST["actions"][key]
    for key in dict.fromkeys((*MINI_DEFAULTS, *_MANIFEST["actions"]))
}
PRESETS = {
    key: (
        _DEFAULT_ICONS.get(key, _LIBRARY_DETAILS[action["library"]][0]),
        _LIBRARY_DETAILS[action["library"]][1],
        action["seconds"],
    )
    for key, action in MINI_ACTIONS.items()
}
