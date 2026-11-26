"""Shared-dialogue application; reuse the installed legacy audio foundation."""
from pathlib import Path

_audio_foundation = Path(__file__).resolve().parents[2] / "woz-audio" / "woz"
if not _audio_foundation.is_dir():
    raise ImportError("Keep the sibling woz-audio folder; it supplies the shared audio drivers.")
__path__.append(str(_audio_foundation))
