"""The system's own voice as an engine: `say` on macOS, espeak-ng on Linux, the speech voices of Windows. Nothing to download, no model in memory; it
sounds plainer than Samvada's voices. `samvada profile use system`, or `samvada term --voice system`."""

from __future__ import annotations

import base64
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
# Windows: PowerShell's System.Speech, the text on stdin as UTF-8, read as plain text
_WINDOWS = """$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$name = {model}
if ($name -eq 'default') {{
  $name = $s.GetInstalledVoices() | Where-Object {{ $_.Enabled -and $_.VoiceInfo.Culture.TwoLetterISOLanguageName -eq {lang} }} |
    ForEach-Object {{ $_.VoiceInfo }} | Sort-Object {{ $_.Culture.Name -ne {locale} }} | Select-Object -First 1 -ExpandProperty Name
}}
$s.SelectVoice($name)
$text = (New-Object IO.StreamReader([Console]::OpenStandardInput(), [Text.Encoding]::UTF8)).ReadToEnd()
$s.SetOutputToWaveFile({out})
$s.Speak($text)
$s.Dispose()
"""
LANGIDS = {"en": 0x09, "zh": 0x04, "ja": 0x11, "fr": 0x0C}  # Windows' primary language ids
_LINE = re.compile(r"^(.+?)\s+([a-z]{2,3}_[A-Z0-9]+)\s+#", re.M)


def program(env: Mapping[str, str]) -> str | None:
    names = {"darwin": ("say",), "linux": ("espeak-ng", "espeak"), "win32": ("powershell",)}.get(sys.platform, ())
    return next((p for p in (shutil.which(n, path=env.get("PATH")) for n in names) if p), None)


def missing() -> str:
    """What to do when there is none, in one line."""
    if sys.platform == "linux":
        return "install espeak-ng with your package manager"
    if sys.platform == "win32":
        return "add a voice for the language in Windows: Settings, Time & language, Speech"
    return "this system has none that Samvada can use"


def speaks(lang: str, model: str = DEFAULT) -> bool:
    """False when Windows is known to have no voice for the language: it has only those of the languages installed there."""
    if sys.platform != "win32" or lang not in LANGIDS or model != DEFAULT:
        return True
    import winreg
    ids = set()
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Speech\Voices\Tokens") as tokens:
            for i in range(winreg.QueryInfoKey(tokens)[0]):
                with winreg.OpenKey(tokens, winreg.EnumKey(tokens, i) + r"\Attributes") as a:
                    ids |= {int(x, 16) & 0x3FF for x in winreg.QueryValueEx(a, "Language")[0].split(";") if x}
    except (OSError, ValueError):
        return True  # not known: the attempt will tell
    return LANGIDS[lang] in ids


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
    if sys.platform == "win32":
        def quoted(s: str) -> str:
            return "'" + re.sub("(['\u2018-\u201b])", r"\1\1", s) + "'"  # PowerShell takes the curly ones for quotes too
        script = _WINDOWS.format(model=quoted(model), lang=quoted(lang), out=quoted(str(out)),
                                 locale=quoted(SAY.get(lang, ("",))[0].replace("_", "-")))
        return [exe, "-NoProfile", "-NonInteractive", "-EncodedCommand", base64.b64encode(script.encode("utf-16-le")).decode("ascii")]
    return [exe, "-v", ESPEAK.get(lang, lang) if model == DEFAULT else model, "-w", str(out), "--stdin"]


def plain(text: str) -> str:
    """Both programs read commands between double brackets out of the text itself: only words may pass."""
    return re.sub(r"\[(?=\[)|\](?=\])", r"\g<0> ", text)
