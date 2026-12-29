"""`samvada doctor`: check everything a voice needs, say what is wrong and how to fix it.

Checks only; it writes nothing and plays nothing. Exit 0 when every language that is on can
speak offline, 1 when one cannot, 2 when a voice map file cannot be read.
"""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path

from . import engines, loads, paths, player, source, system
from .state import State

OK, BAD, NOTE = "✓", "✗", "·"


def _player() -> str:
    if sys.platform == "win32":
        return "winsound (wav)"
    found = [p for p in player.PLAYERS if shutil.which(p)]
    return ", ".join(found)


def _load_problems(v: engines.Voice, home: Path | None, env: Mapping[str, str],
                   seen: dict[str, loads.Load]) -> list[str]:
    """On Windows: does this engine's ONNX Runtime load (loads.py)? Each engine is tried once."""
    if not loads.wanted() or v.engine == "voicevox":  # VOICEVOX brings a runtime of its own
        return []
    found = engines.engine_cmd(v.engine, env)
    if found is None:
        return []
    first = v.engine not in seen
    if first:
        seen[v.engine] = loads.check(found[0], {**env, **v.env, **found[1]}, home)
    load = seen[v.engine]
    if load.state in ("ok", "unknown"):
        return []
    what = "crashes" if load.state == "crashed" else "does not load"
    head = f"engine {v.engine}: its ONNX Runtime {what} on this PC"
    if not first:
        return [f"{head} (see above)"]
    lines = loads.advice(load, loads.system32(env), paths.engines_dir(env) / v.engine,
                         engines.refresh_cmd(v.engine, v.lang), loads.machine())
    return [f"{head} ({load.detail})", *("  " + line for line in lines)]


def run(state: State, env: Mapping[str, str] = os.environ, out=print) -> int:
    status = 0
    out("samvada")
    out(f"  {OK} {source.describe()}")
    if lacks := source.missing():
        out(f"  {NOTE} {', '.join(lacks)} not installed: the source folder needs it since this install was made:"
            f" {source.reinstall()}")
    out("config")
    for name, f in engines.layers(env):
        out(f"  {OK} {name:<8} {f if f else 'samvada voices.toml (the defaults)'}")
    for f in (paths.picked_voices_file(env), paths.owner_voices_file(env)):
        if env.get("SAMVADA_VOICE_MAP") and f.is_file():
            out(f"  {NOTE} {f}: not read, $SAMVADA_VOICE_MAP stands alone")
    pname, pwhere = engines.active_profile(env)
    out(f"  {NOTE} profile {pname} ({pwhere})")
    older = paths.picked_voices_file(env)
    if older.is_file() and pname != "like":
        out(f"  {NOTE} {older} is your older picks: read only as profile like "
            f"(samvada profile use like), not now")
    try:
        voices = engines.load_voices(env=env)
    except engines.VoiceMapError as e:
        out(f"  {BAD} {e}")
        return 2

    dirs = paths.voices_dirs(env)
    loaded: dict[str, loads.Load] = {}
    out("voices")
    for lang, v in voices.items():
        on = state.lang(lang)
        head = f"  {lang}  ({on.value}, {on.where})  {v.engine}  {v.model}  [{v.origin.get('model', 'default')}]"
        problems: list[str] = []
        home = engines.voice_home(v, dirs)
        if home is None:
            problems.append(f"model not found in {', '.join(map(str, dirs))}"
                            f" (samvada voices add {lang}, or `voices pick {lang}`; can't download: "
                            f"samvada voices add {lang} --urls, then --from <folder>)")
        elif v.engine == "piper" and not Path(f"{home / v.model}.json").is_file():
            problems.append(f"{v.model}.json is missing beside the model")
        elif v.engine == "system" and not system.speaks(lang, v.model):
            problems.append(f"no voice for {lang}: {system.missing()}")
        elif v.engine == "voicevox":
            from . import voicevox
            vvm = home / v.model
            names = {str(st.id): st for st in voicevox.styles(vvm)}
            if v.style not in names:
                problems.append(f"style {v.style} is not a speaking style in {vvm.name}")
            else:
                head += f"  {names[v.style].speaker} {names[v.style].style}"
            r = voicevox.root(vvm, env)
            lib, dic = voicevox.runtime_files(r) if r else (None, None)
            if r is None:
                problems.append(f"no onnxruntime/ and dict/ above {vvm} (set VOICEVOX_ROOT)")
            elif lib is None or dic is None:
                problems.append(f"{r}: VOICEVOX's ONNX Runtime library or the dictionary is missing")
        elif v.engine == "kokoro":
            from . import kokoro
            model = Path(v.model) if Path(v.model).is_absolute() else home / v.model
            names = {k.name for k in kokoro.voices(model)}
            if kokoro.voices_file(model) is None:
                problems.append(f"no voices*.bin beside {model}")
            elif v.style not in names:
                problems.append(f"voice {v.style} is not in {kokoro.voices_file(model).name}")
            if "v1.1" in model.name and not model.with_name("config.json").is_file():
                problems.append(f"{model.name} needs its config.json beside it")
        where = engines.engine_where(v.engine, env)
        if where == "broken":
            problems.append(f"engine {v.engine} was made for another Python and cannot run here:"
                            f" {engines.refresh_cmd(v.engine, lang)} installs it again")
        hints = [f"engine {v.engine} is older than this Samvada's pins (it still runs):"
                 f" {engines.refresh_cmd(v.engine, lang)} refreshes it"] if where == "stale" else []
        if where == "missing":
            problems.append(
                f"engine {v.engine} not installed: put the voicevox_core wheel in "
                f"{paths.engines_dir(env) / 'voicevox'} (uv pip install --target <that folder> "
                "<wheel from github.com/VOICEVOX/voicevox_core/releases>)"
                if v.engine == "voicevox" else
                f"engine {v.engine} not installed ({engines.refresh_cmd(v.engine, lang)})")
        backup = engines.backup_cmd(v, dirs, env) if state.online(env).value == "off" else ""
        if backup:
            hints.append(f"no backup voice: if {v.engine} fails, {lang} is silent ({backup} adds one)")
        problems += _load_problems(v, home, env, loaded)
        mark = BAD if problems and on.value == "on" else NOTE if problems else OK
        out(f"{mark}{head}")
        for p in problems + hints:
            out(f"      {p}")
        if home is not None:
            place = v.model if Path(v.model).is_absolute() else f"in {home}"
            shown = {"stale": "samvada (out of date)", "broken": "samvada (made for another Python)"}
            out(f"      {place}; engine from {shown.get(where, where)}")
        if v.origin.get("model", "default") != "default" and not v.license:
            out("      licence: not given (your choice of model: see its own terms)")
        out(f"      order: " + " → ".join(engines.order(v, dirs, state.online(env).value, env)))
        if v.license:
            out(f"      licence: {v.license}")
        if v.credit:
            out(f"      credit: {v.credit}")
        if problems and on.value == "on":
            status = 1

    out("sound")
    found = _player()
    out(f"  {OK if found else BAD} player: {found or 'none of ' + ', '.join(player.PLAYERS)}")
    if not found:
        status = 1
    mode = state.online(env)
    online = ("edge-tts installed" if engines.online_available()
              else "edge-tts not installed")
    out(f"  {NOTE} online: {mode.value} ({mode.where}); {online}")
    return status
