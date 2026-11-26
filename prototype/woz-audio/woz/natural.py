"""Pinned, local CPU speech model; no network or account in the synthesis path."""
import importlib.util
import os
from pathlib import Path
import sys

MODEL_NAME = "kokoro-int8-multi-lang-v1_1"
MODEL_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/{MODEL_NAME}.tar.bz2"
# SHA-256 of the official release archive downloaded and checked on 2026-10-16.
MODEL_SHA256 = "a1e94694776049035c4f2c6529f003aaece993c76aae9a78995831c3c4dcafc6"
MODEL_BYTES = 147031220
VOICES = {
    "kokoro:zf_001": {"sid": 3, "label": "离线中文女声 01 · Kokoro"},
    "kokoro:zf_027": {"sid": 19, "label": "离线中文女声 02 · Kokoro"},
    "kokoro:zm_009": {"sid": 58, "label": "离线中文男声 01 · Kokoro"},
}
REQUIRED = ("model.int8.onnx", "voices.bin", "tokens.txt", "lexicon-zh.txt",
            "lexicon-us-en.txt", "dict/jieba.dict.utf8", "number-zh.fst", "date-zh.fst", "phone-zh.fst")


def data_dir():
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "OneCompanionTwoBodies/woz-audio"
    return Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "one-companion-two-bodies/woz-audio"


def model_dir():
    return data_dir() / "models" / MODEL_NAME


def available(folder=None):
    folder = Path(folder) if folder is not None else model_dir()
    return (importlib.util.find_spec("sherpa_onnx") is not None
            and all((folder / name).is_file() for name in REQUIRED)
            and (folder / "espeak-ng-data").is_dir())


def voice_info(name):
    if name.startswith("edge:"):
        from .online import voice_info as online_info
        return online_info(name)
    if name.startswith("kokoro:"):
        if name not in VOICES:
            raise ValueError("未知自然语音声线，请从列表重新选择")
        return {"engine": "kokoro-local", "model": MODEL_NAME, "model_archive_sha256": MODEL_SHA256,
                "speaker": name.split(":", 1)[1], "sid": VOICES[name]["sid"]}
    return {"engine": "system-offline", "speaker": name}
