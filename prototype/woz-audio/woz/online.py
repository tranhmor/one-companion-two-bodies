"""Explicitly selected online voices. New text is sent to Microsoft Edge TTS."""
import importlib.util
from importlib.metadata import version, PackageNotFoundError

VOICES = {
    "edge:zh-CN-XiaoxiaoNeural": "联网中文 · 晓晓（女声）",
    "edge:zh-CN-YunxiNeural": "联网中文 · 云希（男声）",
    "edge:zh-CN-XiaoyiNeural": "联网中文 · 晓伊（女声）",
}


def available():
    return importlib.util.find_spec("edge_tts") is not None


def voice_info(name):
    if name not in VOICES:
        raise ValueError("未知联网声线，请从列表重新选择")
    try:
        client = version("edge-tts")
    except PackageNotFoundError:
        client = "not-installed"
    return {"engine": "microsoft-edge-online", "speaker": name.split(":", 1)[1],
            "client_version": client, "base_rate_percent": -5,
            "service_model_version": "provider-managed; not pinned"}
