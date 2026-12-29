"""The system's own voice as an engine: `say` on macOS, espeak-ng on Linux. Nothing to download, no model in memory; it
sounds plainer than Samvada's voices. `samvada profile use system`, or `samvada term --voice system`."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

# macOS: the voices each language takes first; without them, the first one the Mac has for it
SAY = {"en": ("en_US", ("Samantha",)), "zh": ("zh_CN", ("Tingting",)), "ja": ("ja_JP", ("Kyoko",)),
       "fr": ("fr_FR", ("Thomas",))}
ESPEAK = {"zh": "cmn", "en": "en-us"}
DEFAULT = "default"  # the model of a voice that leaves the choice to this file
_LINE = re.compile(r"^(.+?)\s+([a-z]{2,3}_[A-Z0-9]+)\s+#", re.M)


def program(env: Mapping[str, str]) -> str | None:
    names = {"darwin": ("say",), "linux": ("espeak-ng", "espeak")}.get(sys.platform, ())
    return next((p for p in (shutil.which(n, path=env.get("PATH")) for n in names) if p), None)


def missing() -> str:
    """What to do when there is none, in one line."""
    if sys.platform == "linux":
        return "install espeak-ng with your package manager"
    return "this system has none that Samvada can use"


def mac_voice(lang: str, listed: str) -> str | None:
    """The voice for a language among those `say -v ?` lists."""
    locale, first = SAY.get(lang, (lang + "_", ()))
    names = [name for name, loc in _LINE.findall(listed) if loc.startswith(locale)]
    return next((n for n in first if n in names), names[0] if names else None)


def command(exe: str, lang: str, model: str, out: Path) -> list[str] | None:
    """The command that writes one wav, the text on its stdin; None: no voice for this language."""
    if sys.platform == "darwin":
        voice = model
        if model == DEFAULT:
            try:
                listed = subprocess.run([exe, "-v", "?"], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                        encoding="utf-8", errors="replace", timeout=10).stdout
            except (OSError, subprocess.TimeoutExpired):
                return None
            voice = mac_voice(lang, listed)
        return [exe, "-v", voice, "-o", str(out), "--file-format=WAVE", "--data-format=LEI16@22050", "-f", "-"] if voice else None
    return [exe, "-v", ESPEAK.get(lang, lang) if model == DEFAULT else model, "-w", str(out), "--stdin"]


def plain(text: str) -> str:
    """Both programs read commands between double brackets out of the text itself: only words may pass."""
    return re.sub(r"\[(?=\[)|\](?=\])", r"\g<0> ", text)
