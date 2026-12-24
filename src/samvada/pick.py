"""`samvada voices pick`: list the voice files for a language, listen, choose (DESIGN 6.1).

The choice goes into the profile in force, `~/.config/samvada/profiles/<name>.toml`; the
owner's `voices.local.toml` stays theirs and wins over every profile. The screen is
prompt_toolkit's, the same on Linux, macOS and Windows; where there is no terminal (a pipe),
a numbered prompt does the same.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import threading
import time
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from importlib import resources

from . import engines, kokoro, paths, player, voicevox

SAMPLES = {
    "en": "Hello. This is the voice that reads your corrections each day. "
          "The rain stopped at dusk, and the city grew quiet and warm.",
    "zh": "你好。这是每天为你读改错的声音。黄昏时雨停了，城市变得安静而温暖。",
    "ja": "こんにちは。毎日あなたの添削を読む声です。夕暮れに雨がやみ、街は静かで温かくなりました。",
    "fr": "Bonjour. Voici la voix qui lit tes corrections chaque jour. "
          "La pluie s'est arrêtée au crépuscule, et la ville est devenue calme et douce.",
}
DEFAULT_SAMPLE = "Hello. This is a sample of this voice."


@dataclass
class Candidate:
    model: str          # what goes into the map: a bare name in a voices folder, or a path
    path: Path          # the file
    license: str = ""   # from a MODEL_CARD beside it, when there is one
    note: str = ""      # facts about the voice (voice_notes.toml)
    terms: str = ""
    mine: str = ""      # the owner's own note (voice-notes.toml)
    engine: str = ""    # "" : the language's engine
    style: str = ""     # VOICEVOX: the style id
    label: str = ""     # VOICEVOX: speaker and style; else the file name
    key: str = ""       # what notes are kept under; else the file name
    credit: str = ""

    @property
    def name(self) -> str:
        return self.label or self.path.name

    @property
    def note_key(self) -> str:
        return self.key or self.path.name

    def same(self, voice: engines.Voice) -> bool:
        """Is this the language's voice now?"""
        return ((self.model == voice.model or str(self.path) == voice.model)
                and (self.style or "") == (voice.style if voice.engine in engines.PY_ENGINES else ""))


def facts() -> dict[str, dict[str, str]]:
    return tomllib.loads(resources.files("samvada").joinpath("voice_notes.toml")
                         .read_text(encoding="utf-8"))


def owner_notes_file(env: Mapping[str, str] = os.environ) -> Path:
    """The owner's notes on how each voice sounds, written by the picker (`n`)."""
    return paths.config_dir(env) / "voice-notes.toml"


def owner_notes(env: Mapping[str, str] = os.environ) -> dict[str, str]:
    try:
        d = tomllib.loads(owner_notes_file(env).read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}
    return {k: v.get("note", "") for k, v in d.items() if isinstance(v, dict)}


def save_note(c: Candidate, text: str, env: Mapping[str, str] = os.environ) -> Path:
    notes = owner_notes(env)
    if text.strip():
        notes[c.note_key] = text.strip()
    else:
        notes.pop(c.note_key, None)
    f = owner_notes_file(env)
    lines = ["# Your notes on how each voice sounds, by file name (VOICEVOX: voicevox:<speaker>/<style>);",
             "# `n` in `samvada voices pick`",
             "# writes them (you may edit this file too).", ""]
    for name, note in notes.items():
        lines += [f"[{_toml_value(name)}]", f"note = {_toml_value(note)}", ""]
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("\n".join(lines), encoding="utf-8")
    c.mine = text.strip()
    return f


def _annotate(cs: list[Candidate], env: Mapping[str, str]) -> list[Candidate]:
    known, mine = facts(), owner_notes(env)
    for c in cs:
        f = known.get(c.note_key, {})
        c.note = c.note or f.get("note", "")
        c.terms = c.terms or f.get("terms", "")
        c.mine = mine.get(c.note_key, "")
    return cs


def describe(c: Candidate) -> list[str]:
    """The lines shown under the list for the voice at the cursor."""
    out = [f"about: {c.note or 'no notes on this file yet'}"]
    terms = c.terms or c.license
    if terms:
        out.append(f"terms: {terms}")
    if c.credit:
        out.append(f"credit: {c.credit}")
    out.append(f"yours: {c.mine or '(none: n to write one)'}")
    out.append(f"file:  {c.path}" + (f"  style {c.style}" if c.style else ""))
    return out


def _card_license(model: Path) -> str:
    """The `License:` line of a Piper MODEL_CARD beside the model (<name>.MODEL_CARD or
    MODEL_CARD), else ""."""
    for card in (model.with_suffix(".MODEL_CARD"), model.parent / "MODEL_CARD"):
        try:
            m = re.search(r"License:\s*(.+)", card.read_text(encoding="utf-8"))
        except OSError:
            continue
        if m:
            return m.group(1).strip()
    return ""


def candidates(lang: str, voice: engines.Voice, dirs: list[Path],
               extra: list[Path] = ()) -> list[Candidate]:
    """The language's voice now first, then each `<lang>_*.onnx` with its `.onnx.json` in the
    voices folders and the extra folders (Piper's naming), and any `.onnx` with its `.onnx.json`
    in an extra folder's `<lang>/` subfolder (the folder names the language), each file once."""
    out: list[Candidate] = []
    seen: set = set()
    # an .onnx file here is a Piper (or Piper Plus) voice, whatever speaks the language now
    onnx_engine = voice.engine if voice.engine in ("piper", "piper-plus") else engines.default_engine(lang)
    if onnx_engine not in ("piper", "piper-plus"):
        onnx_engine = "piper"
    now = engines.voice_home(voice, dirs)
    if now is not None:
        p = (now / voice.model).resolve()
        if voice.engine == "voicevox":
            out += [c for c in _vv(lang, [p], voice.model) if c.style == voice.style]
            seen |= {(p, c.style) for c in out}
        elif voice.engine == "kokoro":
            out += [c for c in _kk(lang, [p], voice.model) if c.style == voice.style]
            seen |= {(p, c.style) for c in out}
        else:
            out.append(Candidate(voice.model, p, voice.license or _card_license(p),
                                 engine=voice.engine, credit=voice.credit))
            seen.add(p)
    base = engines.default_voice(lang)  # the package's own voice: always a way back to it
    home = engines.voice_home(base, dirs) if base and base.engine != "voicevox" else None
    if home is not None and (home / base.model).resolve() not in seen:
        p = (home / base.model).resolve()
        out.append(Candidate(base.model, p, base.license or _card_license(p), engine=base.engine,
                             credit=base.credit))
        seen.add(p)
    places = [(d, f"{lang}_*.onnx") for d in [*dirs, *extra]]
    places += [(d / lang, "*.onnx") for d in extra]  # a folder per language: <dir>/en/, <dir>/ja/
    for d, pattern in places:
        if not d.is_dir():
            continue
        for f in sorted(d.glob(pattern)):
            r = f.resolve()
            if r in seen or f.name.endswith(".opt.onnx") or not Path(f"{f}.json").is_file():
                continue
            seen.add(r)
            model = f.name if d in dirs else str(r)
            out.append(Candidate(model, r, _card_license(r), engine=onnx_engine))
    if lang in voicevox.LANGS:  # VOICEVOX model files: in <voices>/voicevox/, <dir>/<lang>/, <dir>
        vvms: list[Path] = []
        for d in [*(x / "voicevox" for x in dirs), *(x / lang for x in extra)]:
            if d.is_dir():
                vvms += sorted(d.rglob("*.vvm"))
        for d in extra:
            if d.is_dir():
                vvms += sorted(d.glob("*.vvm"))
        for c in _vv(lang, vvms):
            if (c.path, c.style) not in seen:
                seen.add((c.path, c.style))
                out.append(c)
    if lang in kokoro.PREFIXES:  # Kokoro model files: kokoro*.onnx with a voices*.bin beside
        models: list[Path] = []
        for d in dirs:
            if (d / "kokoro").is_dir():
                models += sorted((d / "kokoro").rglob("kokoro*.onnx"))
        for d in extra:
            for place in (d, d / lang):
                if place.is_dir():
                    models += sorted(place.glob("kokoro*.onnx"))
                    models += sorted(place.glob("kokoro*/kokoro*.onnx"))
        for c in _kk(lang, models):
            if (c.path, c.style) not in seen:
                seen.add((c.path, c.style))
                out.append(c)
    return out


def _kk(lang: str, models: list[Path], model: str | None = None) -> list[Candidate]:
    """One candidate per Kokoro voice of this language in the model files."""
    out = []
    for f in models:
        f = f.resolve()
        for v in kokoro.voices(f, lang):
            out.append(Candidate(model or str(f), f, engine="kokoro", style=v.name,
                                 label=f"{v.name}  (Kokoro {v.version})", key=v.key,
                                 terms=kokoro.TERMS, note=v.note))
    return out


def _vv(lang: str, vvms: list[Path], model: str | None = None) -> list[Candidate]:
    """One candidate per speaking style in the model files, with its terms and credit."""
    out, terms_of = [], {}
    for f in vvms:
        f = f.resolve()
        if f.parent not in terms_of:
            terms_of[f.parent] = voicevox.terms(f)
        known = terms_of[f.parent]
        for st in voicevox.styles(f):
            t, credit = known.get(st.speaker, ("", ""))
            if not t and f.name.startswith("n") and "VOICEVOX Nemo" in known:
                t, credit = known["VOICEVOX Nemo"]  # n*.vvm: the VOICEVOX Nemo voices
            note = f"VOICEVOX voice {st.speaker}, style {st.style}"
            if not t:
                note += "; its terms are not in the downloader's README: see voicevox.hiroshiba.jp"
            out.append(Candidate(model or str(f), f, engine="voicevox", style=str(st.id),
                                 label=st.label, key=st.key, terms=t, credit=credit, note=note))
    return out


def _tmpdir() -> tempfile.TemporaryDirectory:
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    return tempfile.TemporaryDirectory(
        prefix="samvada-pick.", dir=runtime if runtime and os.path.isdir(runtime) else None)


def _synth(voice: engines.Voice, c: Candidate, out: Path, text: str | None) -> bool:
    trial = replace(voice, model=str(c.path), engine=c.engine or voice.engine, style=c.style)
    home = engines.voice_home(voice, paths.voices_dirs()) or c.path.parent
    try:
        return engines.offline(trial, text or SAMPLES.get(voice.lang, DEFAULT_SAMPLE), out, home)
    except engines.NoTurn:
        print("samvada: other sessions' voices keep the engine busy; try again in a moment", file=sys.stderr)
        return False


def listen(voice: engines.Voice, c: Candidate, text: str | None = None) -> bool:
    """Speak the language's sample with this file and play it to the end; False when either
    fails (the numbered prompt)."""
    with _tmpdir() as t:
        out = Path(t, "sample.wav")
        return _synth(voice, c, out, text) and player.play(out)


class Listener:
    """Plays samples in the background for the screen: `play` returns at once, and a new
    sample stops the one before it (made or playing). `status` says what it is doing."""

    def __init__(self) -> None:
        self._tmp = _tmpdir()
        self._lock = threading.Lock()
        self._gen = 0
        self._proc = None
        self.status = ""

    def play(self, voice: engines.Voice, c: Candidate, text: str | None = None) -> None:
        with self._lock:
            self._gen += 1
            gen = self._gen
            self._stop_locked()
            self.status = f"making {c.name} …"
        threading.Thread(target=self._run, args=(gen, voice, c, text), daemon=True).start()

    def _run(self, gen: int, voice: engines.Voice, c: Candidate, text: str | None) -> None:
        out = Path(self._tmp.name, f"{gen}.wav")
        ok = _synth(voice, c, out, text)
        with self._lock:
            if gen != self._gen:
                return  # a newer sample was asked for while this one was being made
            if not ok:
                self.status = f"{c.name}: could not speak it"
                return
            self._proc = player.start(out)
            proc = self._proc
            if proc is None:  # Windows, or no player that can be stopped: play to the end
                self.status = f"playing {c.name} (cannot be stopped here)"
            else:  # set with the process, under the lock, so no one reads a stale status
                self.status = f"playing {c.name}   (space again: replay)"
        if proc is None:
            done = player.play(out)
        else:
            done = proc.wait() == 0
        with self._lock:
            if gen == self._gen:
                self._proc = None
                self.status = f"played {c.name}" if done else f"{c.name}: no player could play it"

    def _stop_locked(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=2)
            except Exception:
                self._proc.kill()
        self._proc = None

    def stop(self) -> None:
        with self._lock:
            self._gen += 1
            self._stop_locked()
            self.status = "stopped"

    def close(self) -> None:
        self.stop()
        self._tmp.cleanup()


def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    return json.dumps(str(v), ensure_ascii=False)  # a JSON string is a TOML basic string


def dump_map(data: dict) -> list[str]:
    """A voice map as TOML lines: each language's keys, then its [lang.env] table; nothing
    of what tomllib read is dropped."""
    lines: list[str] = []
    for lang, t in data.items():
        lines.append(f"[{lang}]")
        subs = {k: v for k, v in t.items() if isinstance(v, dict)}
        lines += [f"{k} = {_toml_value(v)}" for k, v in t.items() if not isinstance(v, dict)]
        lines.append("")
        for k, sub in subs.items():
            lines.append(f"[{lang}.{k}]")
            lines += [f"{kk} = {_toml_value(vv)}" for kk, vv in sub.items()]
            lines.append("")
    return lines


def save(lang: str, c: Candidate, env: Mapping[str, str] = os.environ) -> Path:
    """Record the choice in the owner's file of the profile in force (its other languages
    stay as they were)."""
    name, _ = engines.active_profile(env)
    src = paths.profile_file(name, env)  # for `like`, maybe the older voices.toml
    f = paths.profiles_dir(env) / f"{name}.toml"
    try:
        data = tomllib.loads(src.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        data = {}
    old = data.get(lang, {})
    keep = {"env": old["env"]} if "env" in old and old.get("engine") in (None, c.engine) else {}
    data[lang] = {"engine": c.engine, "model": c.model} if c.engine else {"model": c.model}
    if c.style:
        data[lang]["style"] = c.style
    data[lang]["license"] = (c.license or c.terms
                             or "unknown: chosen with samvada voices pick; see its model card")
    data[lang]["credit"] = c.credit  # "" clears the credit of the voice it replaces
    data[lang].update(keep)  # the owner's [lang.env] stays while the engine does
    lines = [f"# Profile {name}: written by `samvada voices pick` while {name} is in force; it",
             "# rewrites this file. Your own changes go in ../voices.local.toml, which wins over",
             "# every profile.", ""] + dump_map(data)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("\n".join(lines), encoding="utf-8")
    return f


def overridden(lang: str, env: Mapping[str, str] = os.environ) -> str:
    """A line saying the owner's own file sets this language's model, else ""."""
    own = paths.owner_voices_file(env)
    try:
        t = tomllib.loads(own.read_text(encoding="utf-8")).get(lang, {})
    except (OSError, tomllib.TOMLDecodeError):
        return ""
    return f"note: {own} sets {lang}.model, and it wins over a pick" if "model" in t else ""


def terms_short(c: Candidate) -> str:
    """The terms in a few words, for a table (the full text stays in `describe`). A summary
    by rule of thumb; the voice's own terms decide."""
    t = c.terms or c.license
    low = t.lower()
    if not t:
        return "unknown"
    if "非商用（" in t or "non-commercial" in low or "-nc-" in low or " nc " in low:
        return "non-commercial only"
    if "除いて" in t:
        return "free, with exceptions; companies ask first" if "企業" in t else "free, with exceptions"
    if "商用利用の場合は" in t and "問い合わせ" in t:
        return "non-commercial; commercial: ask first"
    if "企業" in t or "法人" in t:
        return "free for people; companies ask first"
    if "by-sa" in low:
        return "free, credit, share alike"
    if "public domain" in low or "cc0" in low:
        return "free, no conditions"
    if "商用・非商用" in t or "commercial use allowed" in low or "cc by 4.0" in low or "cc-by 4.0" in low:
        return "free, with credit"
    if "research" in low:
        return "research licence"
    if "apache" in low:
        return "free (Apache-2.0)"
    return t[:40]


def about_short(c: Candidate) -> str:
    """The first part of the facts: who speaks and the accent, cut at a word; for a VOICEVOX
    style (whose name already says who) its credit."""
    if c.engine == "voicevox":
        return c.credit or "credit: see its terms"
    if c.engine == "kokoro":  # "Kokoro v1.0, Mandarin Chinese, female; … grade …: C | MM minutes | D"
        sex = c.note.split(", ")[2].split(";")[0] if c.note.count(", ") >= 2 else ""
        grade = c.note.rsplit(": ", 1)[1].rsplit("| ", 1)[-1] if "grade" in c.note else ""
        extra = f"grade {grade}" if grade else ("pro data, >100 h" if "LongMaoData" in c.note
                                                 else "synthetic data" if "synthetic" in c.note else "")
        return f"Kokoro, {sex}" + (f", {extra}" if extra else "")
    text = (c.note or "").split(", trained")[0].split(" (")[0].split(";")[0]
    if len(text) <= 60:
        return text
    return text[:60].rsplit(" ", 1)[0].rstrip(",:") + " …"


def table(langs: list[str], voices: dict[str, engines.Voice],
          lists: dict[str, list[Candidate]]) -> str:
    """Every tab's voices as Markdown tables; VOICEVOX grouped by speaker (styles in a row)."""
    out = []
    for lang in langs:
        items = lists[lang]
        out += [f"## {lang} ({len(items)} voices)", ""]
        files = [c for c in items if c.engine != "voicevox"]
        if files:
            out += ["| now | voice | engine | about | terms | yours |", "|---|---|---|---|---|---|"]
            out += [f"| {'●' if c.same(voices[lang]) else ''} | {c.name} | {c.engine or voices[lang].engine} "
                    f"| {about_short(c)} | {terms_short(c)} | {c.mine} |" for c in files]
            out.append("")
        vv: dict[str, list[Candidate]] = {}
        for c in items:
            if c.engine == "voicevox":  # key: voicevox:<speaker>/<style>
                vv.setdefault(c.key.split(":", 1)[1].rsplit("/", 1)[0], []).append(c)
        if vv:
            out += [f"VOICEVOX: {len(vv)} speakers, {sum(map(len, vv.values()))} styles", "",
                    "| now | speaker | styles (id) | terms | credit |", "|---|---|---|---|---|"]
            for speaker, cs in vv.items():
                now = "●" if any(c.same(voices[lang]) for c in cs) else ""
                st = ", ".join(f"{c.key.rsplit('/', 1)[1]} ({c.style})" for c in cs)
                out.append(f"| {now} | {speaker} | {st} | {terms_short(cs[0])} | {cs[0].credit} |")
            out.append("")
    return "\n".join(out)


def cells(text: str) -> int:
    """How many terminal columns the text takes: CJK characters take two."""
    from prompt_toolkit.utils import get_cwidth
    return get_cwidth(text)


def pad(text: str, width: int) -> str:
    """Cut or pad the text to exactly `width` terminal columns."""
    out, used = [], 0
    for ch in text:
        n = cells(ch)
        if used + n > width:
            break
        out.append(ch)
        used += n
    return "".join(out) + " " * (width - used)


def columns(w: int) -> list[tuple[str, int]]:
    """The screen's table columns for a terminal `w` wide: (title, width); the last takes
    the rest."""
    cols = [("now", 4), ("voice", 40), ("engine", 11)]
    if w >= 130:
        cols += [("about", 40), ("terms", 28)]
    else:
        cols += [("terms", 28)]
    used = sum(n for _, n in cols)
    return cols + [("yours" if w >= 130 else "yours / about", max(0, w - used - 1))]


def row(c: Candidate, voice: engines.Voice, cols: list[tuple[str, int]]) -> str:
    cell = {"now": " ●" if c.same(voice) else "", "voice": c.name, "engine": c.engine or voice.engine,
            "about": about_short(c),
            "terms": terms_short(c), "yours": c.mine,
            "yours / about": c.mine or about_short(c)}
    return "".join(pad(cell[t], n - 1) + " " if n else "" for t, n in cols)  # a space between cells


# ---- the screens -------------------------------------------------------------------------

BUTTONS = (("listen", "▶ listen"), ("stop", "■ stop"), ("use", "✓ use"), ("note", "✎ note"),
           ("prev", "◀"), ("next", "▶"), ("quit", "✕ quit"))
KEYS = {"q": "quit", "escape": "quit", "s": "stop", " ": "listen", "n": "note", "enter": "use",
        "up": "up", "k": "up", "down": "down", "j": "down", "pagedown": "pgdn", "pageup": "pgup",
        "left": "prev", "h": "prev", "right": "next", "l": "next", "tab": "next"}
KEYS_HELP = "keys: ↑↓ PgUp PgDn  space listen  s stop  enter use  n note  ←→ language  q quit"
MOUSE_HELP = "mouse: click listens, double-click uses, wheel scrolls (Shift+drag selects text)"
DOUBLE_CLICK = 0.4  # seconds
# The terminal's own 16 colours, so it fits a light and a dark theme; $NO_COLOR leaves the
# bold, underlined and reversed text, which says the same.
STYLE = {"title": "bold", "tab": "bold", "tab.now": "bold reverse ansicyan", "head": "bold underline",
         "row.now": "bold ansigreen", "row.at": "reverse", "button": "reverse", "message": "ansigreen",
         "dim": "dim"}


def _screen(voices: dict[str, engines.Voice], langs: list[str], lists: dict[str, list[Candidate]],
            env: Mapping[str, str], sound: Listener, input=None, output=None):
    """The full screen, a prompt_toolkit Application; `input` and `output` are a test's."""
    from prompt_toolkit.application import Application
    from prompt_toolkit.data_structures import Point
    from prompt_toolkit.filters import Condition
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout import (ConditionalContainer, Dimension, FormattedTextControl,
                                       HSplit, Layout, Window)
    from prompt_toolkit.mouse_events import MouseEventType
    from prompt_toolkit.styles import Style
    from prompt_toolkit.widgets import TextArea

    at = {"lang": 0, "msg": "", "noting": None, "click": (None, 0.0)}
    pos = {l: 0 for l in langs}

    def lang() -> str:
        return langs[at["lang"]]

    def now() -> Candidate | None:
        items = lists[lang()]
        return items[pos[lang()]] if items else None

    def width() -> int:
        return app.output.get_size().columns

    def act(action: str) -> None:
        at["msg"] = ""
        l, c, n = lang(), now(), len(lists[lang()])
        if action == "quit":
            app.exit(result=0)
        elif action == "stop":
            sound.stop()
        elif action in ("prev", "next"):
            at["lang"] = (at["lang"] + (1 if action == "next" else -1)) % len(langs)
        elif c is None:
            return
        elif action in ("up", "down"):
            pos[l] = (pos[l] + (1 if action == "down" else -1)) % n
        elif action in ("up3", "down3", "pgup", "pgdn"):  # no wrap: they stop at the ends
            info = rows.render_info
            step = 3 if action.endswith("3") else max(1, info.window_height if info else 10)
            pos[l] = min(n - 1, max(0, pos[l] + (step if action in ("down3", "pgdn") else -step)))
        elif action == "listen":
            sound.play(voices[l], c)
        elif action == "note":
            at["noting"] = c
            field.text = ""
            app.layout.focus(field)
        elif action == "use":
            f = save(l, c, env)
            voices[l] = replace(voices[l], model=c.model, engine=c.engine or voices[l].engine,
                                style=c.style)
            at["msg"] = f"{l} now uses {c.name} (saved in {f})"

    def click(do):
        """A mouse handler: the wheel scrolls the list anywhere, a click does `do`."""
        def handler(event):
            if at["noting"] is not None:  # a note is being typed: the mouse waits
                return None
            if event.event_type == MouseEventType.SCROLL_UP:
                act("up3")
            elif event.event_type == MouseEventType.SCROLL_DOWN:
                act("down3")
            elif event.event_type == MouseEventType.MOUSE_UP:
                do()
            else:
                return NotImplemented
            return None
        return handler

    def on_tab(i: int):
        def do() -> None:
            at.update(lang=i, msg="")
        return click(do)

    def on_row(i: int):
        def do() -> None:
            last, when = at["click"]
            double = last == (lang(), i) and time.monotonic() - when < DOUBLE_CLICK
            at["click"] = (None, 0.0) if double else ((lang(), i), time.monotonic())
            pos[lang()] = i
            act("use" if double else "listen")
        return click(do)

    def tabs():
        out = [("class:title", f"samvada voices pick · profile {engines.active_profile(env)[0]}   ")]
        for i, l in enumerate(langs):
            out += [("class:tab.now", f"[{l}]", on_tab(i)) if l == lang() else ("class:tab", f" {l} ", on_tab(i)),
                    ("", "  ")]
        return out

    def header():
        head, n = "".join(pad(t, k - 1) + " " if k else "" for t, k in columns(width())), len(lists[lang()])
        info = rows.render_info
        if info and n > info.window_height:
            where_ = f" {pos[lang()] + 1}/{n}"
            head = pad(head, max(0, width() - 1 - len(where_))) + where_
        return [("class:head", head)]

    def table_rows():
        l, cols = lang(), columns(width())
        if not lists[l]:
            return [("", f"no voice files for {l}")]
        out = []
        for i, c in enumerate(lists[l]):
            style = "class:row.at" if i == pos[l] else "class:row.now" if c.same(voices[l]) else ""
            out += [(style, row(c, voices[l], cols), on_row(i)), ("", "\n")]
        return out[:-1]

    def about():
        c = now()
        return "\n".join("  " + d for d in describe(c)) if c else ""

    def buttons():
        out = []
        for name, label in BUTTONS:
            out += [("class:button", f"[ {label} ]", click(lambda name=name: act(name))), ("", " ")]
        return out

    def help_line() -> str:
        both = f"{KEYS_HELP}   {MOUSE_HELP}"
        return both if len(both) < width() else KEYS_HELP

    def noted(buffer) -> bool:
        c, at["noting"] = at["noting"], None
        at["msg"] = f"note saved in {save_note(c, buffer.text, env)}"
        app.layout.focus(rows)
        return False

    keys = KeyBindings()
    for key, action in KEYS.items():
        keys.add(key)(lambda event, action=action: act(action))
    everywhere, typing = KeyBindings(), Condition(lambda: at["noting"] is not None)

    @everywhere.add("c-c")
    def _(event) -> None:
        event.app.exit(result=0)

    @everywhere.add("escape", filter=typing, eager=True)
    def _(event) -> None:
        at["noting"] = None
        app.layout.focus(rows)

    def line(text, style: str = "", **kw) -> Window:
        return Window(FormattedTextControl(text), height=1, style=style, **kw)

    rows = Window(FormattedTextControl(table_rows, focusable=True, show_cursor=False, key_bindings=keys,
                                       get_cursor_position=lambda: Point(0, pos[lang()])),
                  height=lambda: Dimension(min=1, preferred=max(1, len(lists[lang()]))),
                  dont_extend_height=True)
    field = TextArea(multiline=False, height=1, accept_handler=noted,
                     prompt=lambda: f"your note on {at['noting'].name if at['noting'] else ''}: ")
    body = HSplit([
        line(tabs), line(header), rows,
        Window(FormattedTextControl(about), height=lambda: Dimension(
            min=0, preferred=len(describe(now())) if now() else 0), dont_extend_height=True),
        Window(),  # what is left over
        line(lambda: overridden(lang(), env)), line("● the voice now", "class:dim"),
        ConditionalContainer(field, typing),
        ConditionalContainer(line(lambda: at["msg"] or sound.status, "class:message"), ~typing),
        line(buttons), line(help_line, "class:dim")])
    app = Application(layout=Layout(body, focused_element=rows), key_bindings=everywhere,
                      full_screen=True, mouse_support=True, style=Style.from_dict(STYLE), input=input, output=output,
                      refresh_interval=0.15)  # a sample is made and played meanwhile: show its state
    app.ttimeoutlen = 0.05  # Esc alone quits at once
    return app


def _tui(voices: dict[str, engines.Voice], langs: list[str], lists: dict[str, list[Candidate]],
         env: Mapping[str, str]) -> int:
    sound = Listener()
    try:
        return _screen(voices, langs, lists, env, sound).run()
    finally:
        sound.close()


def _no_screen() -> str:
    """Why the full screen cannot open here; "" when it can."""
    try:
        from prompt_toolkit.output import create_output
        from prompt_toolkit.utils import is_dumb_terminal
    except ImportError as e:
        return f"{e}; install samvada again, with its dependencies"
    if is_dumb_terminal():
        return f"TERM is {os.environ.get('TERM', '')}"
    try:
        create_output()
    except Exception as e:  # Windows: a terminal that is no console (an old Git Bash window)
        return str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
    return ""


def _prompt(voices: dict[str, engines.Voice], langs: list[str],
            lists: dict[str, list[Candidate]], env: Mapping[str, str]) -> int:
    for lang in langs:
        items = lists[lang]
        while True:
            print(f"\n{lang}:")
            for i, c in enumerate(items, 1):
                mark = "●" if c.same(voices[lang]) else " "
                print(f"  {i} {mark} {c.name}")
                for d in describe(c)[:-1]:
                    print(f"        {d}")
            note = overridden(lang, env)
            if note:
                print(f"  {note}")
            try:
                a = input("number to listen, u <number> to use, n <number> <note>, "
                          "enter: next language, q quit: ").split()
            except EOFError:
                return 0
            if not a:
                break
            if a[0] == "q":
                return 0
            if a[0] == "n" and len(a) >= 2:
                try:
                    c = items[int(a[1]) - 1]
                except (ValueError, IndexError):
                    continue
                print(f"note saved in {save_note(c, ' '.join(a[2:]), env)}")
                continue
            use = a[0] == "u"
            try:
                c = items[int(a[-1]) - 1]
            except (ValueError, IndexError):
                continue
            if use:
                print(f"{lang} now uses {c.name} (saved in {save(lang, c, env)})")
                voices[lang] = replace(voices[lang], model=c.model, engine=c.engine or voices[lang].engine,
                                       style=c.style)
            elif not listen(voices[lang], c):
                print(f"{c.name}: could not speak or play it")
    return 0


def dirs_file(env: Mapping[str, str] = os.environ) -> Path:
    """The folders `--dir` named last time: the picker looks there when none is given."""
    return paths.state_dir(env) / "pick-dirs"


def _check_dir(d: Path) -> None:
    if d.is_dir():
        return
    import difflib
    near = difflib.get_close_matches(d.name, [x.name for x in d.parent.iterdir() if x.is_dir()]
                                     if d.parent.is_dir() else [], n=1)
    hint = f" (did you mean {d.parent / near[0]}?)" if near else ""
    raise LookupError(f"voices pick: no folder {d}{hint}")


def main(args: list[str], voices: dict[str, engines.Voice],
         env: Mapping[str, str] = os.environ) -> int:
    """`voices pick [<lang>...] [--dir DIR]... [--plain | --table]`."""
    extra, langs, plain, as_table = [], [], False, False
    it = iter(args)
    for a in it:
        if a == "--dir":
            d = next(it, None)
            if d is None:
                raise LookupError("--dir needs a folder")
            extra.append(Path(d).expanduser())
        elif a == "--plain":
            plain = True
        elif a == "--table":
            as_table = True
        elif a in voices:
            langs.append(a)
        else:
            raise LookupError(f"voices pick: unknown {a} (a language: {' '.join(voices)})")
    langs = langs or list(voices)
    for d in extra:  # a folder that is not there is a typo, never silence
        _check_dir(d)
    remembered = dirs_file(env)
    if extra:
        remembered.parent.mkdir(parents=True, exist_ok=True)
        remembered.write_text("".join(f"{d.resolve()}\n" for d in extra), encoding="utf-8")
    else:
        try:
            extra = [Path(l) for l in remembered.read_text(encoding="utf-8").splitlines() if l]
        except OSError:
            extra = []
        gone = [d for d in extra if not d.is_dir()]
        extra = [d for d in extra if d.is_dir()]
        if gone:
            print(f"samvada: the folders of last time are gone, not looked in: "
                  f"{' '.join(map(str, gone))}", file=sys.stderr)
    dirs = paths.voices_dirs(env)
    lists = {l: _annotate(candidates(l, voices[l], dirs, extra), env) for l in langs}
    if as_table:
        print(table(langs, voices, lists))
        return 0
    tty = sys.stdin.isatty() and sys.stdout.isatty()
    if not plain and tty:
        why = _no_screen()
        if not why:
            return _tui(voices, langs, lists, env)
        print(f"samvada: no full screen here ({why}): a plain list", file=sys.stderr)
    elif not plain:
        print("samvada: not a terminal, so a plain list (run it in a terminal for the full screen)",
              file=sys.stderr)
    return _prompt(voices, langs, lists, env)
