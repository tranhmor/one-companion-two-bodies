"""Legacy WoZ app with a compatibility route to the shared-dialogue app."""
from pathlib import Path

# Existing --mode workshop commands and installed scripts remain valid.
_dialogue_modules = Path(__file__).resolve().parents[2] / "shared-dialogue" / "woz"
if _dialogue_modules.is_dir():
    __path__.append(str(_dialogue_modules))
