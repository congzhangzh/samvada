"""The `samvada` command."""

from __future__ import annotations

import json
import os
import sys
import zipfile

from pathlib import Path

from . import __version__, engines, packs, paths, pys, voicepack, voicepkg
from .presence import Decision, where
from .speak import say, speak
from .state import ONLINE_MODES, OUTPUTS, State, session_key

USAGE = """\
usage: samvada speak [--wait] [--save DIR] <lang> "<text>" [<lang> "<text>" ...]
                                       play in this order, in its turn, in the background:
                                       returns when the clips are made (--wait: when heard;
                                       --save: write the clips, play nothing)
       samvada <lang> "<text>" ...     the same
       samvada status                  where the voice goes now and why; languages; online mode
       samvada [--session] mute ["<why>"] | unmute
       samvada [--session] lang [--enable-<lang>]... [--disable-<lang>]... [--reset] [--list|-l]
                                       e.g. lang --enable-zh --disable-ja; --list: every
                                       language, on or off, where that was set, its voice pack
       samvada [--session] lang [on|off <lang>... | reset]   the older form, kept
       samvada [--session] online [off|fallback|always]     default off: local voices only
       samvada [--session] output [inline|relay]            who makes the sound. inline (default): this
                                       computer; relay: the terminal you sit at, over ssh, when it
                                       understands the voice message (nothing is played here)
       samvada term [--voice samvada|system] [--log FILE] <command>...
                                       makes any terminal understand it: samvada term ssh myserver runs
                                       ssh and speaks here what the server's Samvada relays; system: the
                                       computer's own voice (macOS; Linux with espeak-ng), no download
       samvada take <lang>             for terminals that do it themselves: speak the text on stdin; prints one
                                       word: ok mute lang full bad off; take --ask [<lang>]: could it?
       samvada presence [phone]        phone: the owner just wrote from the phone
       samvada voices [list]           the voice packs: installed where, size, engine
       samvada voices add <lang>... [--piper] [--engine auto|always|never] [--urls | --from DIR]
                                       verify and install, from its samvada-voice-<lang>
                                       package when installed, else downloaded once: Kokoro
                                       for en, zh and fr (the best sound), Piper Plus for ja;
                                       --piper: the smaller Piper voice instead;
                                       --urls: download nothing, print where each file is;
                                       --from DIR: install what you downloaded, no network
       samvada voices verify [<lang>...] | remove <lang>...
                                       remove: moved aside to voices-backups/<date>, never deleted
       samvada voices pack <lang>... [--piper | --kokoro] [-o FILE]
                                       one zip of installed voices to hand on; the other side:
                                       samvada voices add --from FILE (no network)
       samvada voices pick [<lang>...] [--dir DIR]... [--plain | --table]
                                       listen to each voice file of a language and choose one
                                       (no language: all, ←→ between them); saved in
                                       ~/.config/samvada/voices.toml (voices.local.toml still
                                       wins); --dir: more folders, remembered for next time,
                                       with <lang>_*.onnx files or a folder per language
                                       (DIR/en/, DIR/ja/); --table: every voice as a table
                                       (who, terms, your note), nothing played
       samvada doctor                  check every voice, engine, config file and player
       samvada setup [--agent claude|codex] [--native zh] [--langs en,zh] [--table|--no-table]
                     [--ipa|--no-ipa] [--speak-alias[=replace]|--no-speak-alias] [--dry-run]
                     [--call <name>|--no-call] [--path|--no-path] [--uninstall]
                                       the tutor's rule, the skill and the hooks for an agent:
                                       correct each message, speak the summary; --table also
                                       shows each message in every language (--ipa: with an
                                       IPA row under English); --speak-alias adds a `speak`
                                       command for samvada speak; --call: what the agent
                                       calls you (asked once at a terminal; none: "you");
                                       a standalone bundle goes on PATH (--no-path: not)
       samvada [--session] profile [use <name> | reset | list]
                                       voice profiles: kokoro (the default: Kokoro for en, zh,
                                       fr where installed, Piper its fallback), balanced
                                       (Piper first, Kokoro the fallback of en, zh), system (the
                                       computer's own voices, nothing to download) and yours
                                       (any name, in ~/.config/samvada/profiles/<name>.toml)
       samvada engines [stop]          the warm engines running (Kokoro, VOICEVOX keep their
                                       model loaded between sentences); stop: stop them all
       samvada config [--list|-l]      each voice's engine, model and online voice, and where
                                       it came from: default, yours or $SAMVADA_VOICE_MAP
       samvada config --init           start ~/.config/samvada/voices.local.toml (only when
                                       none exists; Samvada never writes it after that)
       samvada update [--check | --back] [--yes]
                                       a newer release? shows what is new, asks, installs it
                                       (signature checked); --back: one step back. No update
                                       check happens unless you run this or turn it on:
       samvada update --auto-check on|off
                                       off by default; on: once a day, at a terminal only
       samvada hook prompt|stop        run by the agent's hooks (JSON on stdin)
       samvada version | --version      --version: with the commit it was made from

--session  the setting holds for this session only (Claude Code session, pys window or tty)
env        SAMVADA=on|off  force playing or silence for one call
           SAMVADA_ONLINE=off|fallback|always  the online mode for one call
           SAMVADA_OUTPUT=inline|relay  who makes the sound, for one call; it wins over the setting
           SAMVADA_DEBUG=1  show engine output;  SAMVADA_SESSION=<key>
           SAMVADA_VOICES=<dir>  SAMVADA_ENGINES=<dir>  the folders of the voices and engines
           SAMVADA_VOICE_MAP=<file>  a whole other voice map, in place of the defaults and yours
           SAMVADA_WAIT=1  speak waits until its message is heard
           SAMVADA_PROFILE=<name>  the profile for one call; SAMVADA_WARM=off  no warm engines;
           SAMVADA_WARM_IDLE=<s>, SAMVADA_WARM_FREE_MB=<MB>  a warm engine stays loaded; it leaves only when nobody
                                  spoke for so long (600) and less memory than this is available (3000)
           HF_ENDPOINT, HF_TOKEN  a Hugging Face mirror; a token against rate limits (optional)
           SAMVADA_DOWNLOAD=urls  voices add prints the URLs and downloads nothing (auto: download)
exit       0 played, or silent by decision; 1 a language failed; 2 bad usage

""" + "{hint}"


HINT = """\
Can't download, or want to fetch the files yourself?
  samvada voices add en zh --urls        where each file is (GitHub, Hugging Face), with its
                                         size and sha256; nothing is downloaded
                                         (or SAMVADA_DOWNLOAD=urls samvada voices add en zh)
  samvada voices add en zh --from DIR    install from DIR, any file names, no network"""
USAGE = USAGE.replace("{hint}", HINT)

VOICES_USAGE = """\
usage: samvada voices [list]
       samvada voices add <lang>... [--piper | --kokoro] [--engine auto|always|never] [--urls | --from DIR]
       samvada voices verify [<lang>...] | remove <lang>...
                                       remove: moved aside to voices-backups/<date>, never deleted
       samvada voices pack <lang>... [--piper | --kokoro] [-o FILE]
                                       one zip of installed voices to hand on; the other side:
                                       samvada voices add --from FILE (no network)
       samvada voices pick [<lang>...] [--dir DIR]... [--plain | --table]

add     downloads each language's voice pack once (samvada's GitHub release, else Hugging
        Face file by file), checks every file's size and sha256, installs its engine (auto:
        when missing; never; always)
        en, zh, fr: Kokoro, the default (fr speaks with en's model); ja: Piper Plus;
        a language whose samvada-voice-<lang> package is installed: that Piper voice
--piper   the Piper voice of each language instead: smaller, and Kokoro's fallback
--kokoro  Kokoro only: an error for a language it does not speak
--urls  download nothing: print each file's URLs, size and sha256 (SAMVADA_DOWNLOAD=urls too)
--from  install from a folder of downloaded files, matched by size and sha256, no network,
        or from a voice pack (`voices pack`): every language in it when none is named
pack    the installed voice packs of these languages in one zip, with their terms
        (LICENSES.md); engines stay out (one platform, one Python each)

""" + HINT


def download_hint(langs: list[str], flag: str = "") -> str:
    what = " ".join(langs) + flag
    return (f"can't download? samvada voices add {what} --urls shows where to get the files; "
            f"then samvada voices add {what} --from <folder>")


class Usage(Exception):
    pass


def _phone_marks(state: State) -> list:
    return [state.root / "presence" / "phone", paths.legacy_state_dir() / "remote"]


def _where(state: State) -> Decision:
    """Whether to speak at all. In relay mode this computer's screen says nothing about the listener: only a mute counts
    here, and the other end decides the rest."""
    out = state.output()
    if out.value == "relay" and (os.environ.get("SAMVADA") or os.environ.get("SPEAK")) not in ("on", "off"):
        if muted := state.muted():
            return Decision(False, ("muted: " if muted[0] == "global" else "muted for this session: ") + muted[1])
        return Decision(True, f"relay: the terminal you sit at speaks ({out.where})")
    return where(state, _phone_marks(state))


def _langs_line(state: State, voices: dict) -> str:
    dirs = paths.voices_dirs()
    parts = []
    for lang, voice in voices.items():
        s = state.lang(lang)
        pack = "" if engines.has_pack(voice, dirs) else ", no voice pack"
        parts.append(f"{lang} {s.value}({s.where}{pack})")
    return "languages: " + "  ".join(parts)


def _show(state: State, voices: dict, full: bool) -> None:
    print(_langs_line(state, voices))
    if full:
        mode = state.online()
        note = ""
        if mode.value != "off" and not engines.online_available():
            note = "  (edge-tts is not installed: pip install 'samvada[online]')"
        print(f"online: {mode.value} ({mode.where}){note}")
        print(f"output: {state.output().value} ({state.output().where})")
        print("voices: " + "  ".join(str(d) for d in paths.voices_dirs()))
        for lang, voice in voices.items():
            print(f"  {lang}: " + " → ".join(engines.order(voice, paths.voices_dirs(),
                                                            mode.value)))
    print(f"session: {state.key or 'none (no Claude session, pys window or tty)'}")


LANG_USAGE = ("usage: samvada [--session] lang [--enable-<lang>]... [--disable-<lang>]... "
              "[--reset] [--list|-l]\n"
              "       samvada [--session] lang [on|off <lang>... | reset]")


def _unknown(lang: str, voices: dict) -> Usage:
    return Usage(f"unknown language {lang} (one of: {' '.join(voices)})")


def _lang_flags(args: list[str], voices: dict) -> tuple[dict[str, str], bool, bool, bool]:
    """--enable-zh --disable-ja --reset --list -s → ({zh: on, ja: off}, reset, list, session)."""
    changes: dict[str, str] = {}
    reset = listing = session = False
    for a in args:
        if a in ("--list", "-l"):
            listing = True
        elif a == "--reset":
            reset = True
        elif a in ("--session", "-s"):
            session = True
        elif a.startswith(("--enable-", "--disable-")):
            value = "on" if a.startswith("--enable-") else "off"
            lang = a.split("-", 3)[3]
            if lang not in voices:
                raise _unknown(lang, voices)
            if changes.get(lang, value) != value:
                raise Usage(f"{lang} is both enabled and disabled")
            changes[lang] = value
        else:
            raise Usage(f"unknown lang option {a}\n{LANG_USAGE}")
    return changes, reset, listing, session


def _lang_list(state: State, voices: dict) -> None:
    """One row per supported language: on or off, where that was set, its voice pack."""
    dirs = paths.voices_dirs()
    rows = [("lang", "voice", "set in", "voice pack")]
    for lang, voice in voices.items():
        s = state.lang(lang)
        where_ = s.where
        scopes = state.lang_scopes(lang)
        if s.where == "session" and "global" in scopes:
            where_ += f" (global: {scopes['global']})"
        found = engines.voice_home(voice, dirs)
        pack = f"installed in {found}" if found else f"not installed: samvada voices add {lang}"
        rows.append((lang, s.value, where_, pack))
    widths = [max(len(r[i]) for r in rows) for i in range(3)]
    for r in rows:
        print("  ".join(c.ljust(w) for c, w in zip(r, widths)) + "  " + r[3])
    print(f"session: {state.key or 'none (no Claude session, pys window or tty)'}")


def _lang(rest: list[str], session: bool, state: State, voices: dict) -> int:
    if rest[:1] in (["-h"], ["--help"]):
        print(LANG_USAGE)
        return 0
    listing = False
    if not rest:
        pass
    elif rest[0] == "reset" and len(rest) == 1:  # the older form
        state.reset_langs(session)
    elif rest[0] in ("on", "off") and len(rest) >= 2:
        unknown = [l for l in rest[1:] if l not in voices]
        if unknown:
            raise _unknown(unknown[0], voices)
        state.set_langs(session, rest[0], rest[1:])
    elif rest[0].startswith("-"):
        changes, reset, listing, in_session = _lang_flags(rest, voices)
        session = session or in_session
        if session and (reset or changes):
            state.scope_dir(True)  # no session here: say so before anything changes
        if reset:
            state.reset_langs(session)
        if changes:
            state.apply_langs(session, changes)
    else:
        raise Usage(LANG_USAGE)
    if listing:
        _lang_list(state, voices)
    else:
        _show(state, voices, full=False)
    return 0


def _pairs(args: list[str], voices: dict) -> list[tuple[str, str]]:
    if not args or len(args) % 2:
        raise Usage(f'usage: samvada speak <{"|".join(voices)}> "text" [<lang> "text" ...]')
    pairs = list(zip(args[::2], args[1::2]))
    for lang, _ in pairs:
        if lang not in voices:
            raise Usage(f"unknown language {lang} (one of: {' '.join(voices)})")
    return pairs


def run(argv: list[str]) -> int:
    env = os.environ
    state = State(paths.state_dir(env), session_key(env), legacy=paths.legacy_state_dir(env))
    session = bool(argv) and argv[0] in ("--session", "-s")
    if session:
        argv = argv[1:]
    cmd, rest = (argv[0], argv[1:]) if argv else ("", [])

    if cmd in ("-h", "--help", "help"):
        print(USAGE)
        return 0
    if cmd in ("version", "--version"):
        from . import source
        # `version` of a release stays these two words: `samvada update` of the releases already out checks a new one by them
        plain = cmd == "version" and source.root() is None
        print(f"samvada {__version__ if plain else source.describe()}")
        return 0
    if cmd == "setup":
        from .agents import setup
        return setup.main(rest)
    if cmd == "hook":
        from .agents import hooks
        if rest not in (["prompt"], ["stop"]):
            raise Usage("usage: samvada hook prompt|stop")
        return hooks.run(rest[0], state, _where)
    if cmd == "term":
        from . import term
        return term.main(rest)
    if cmd == "update":
        from . import update
        return update.command(rest, state.root)
    if cmd == "config":
        return _config(rest, env)
    if cmd == "profile":
        return _profile(rest, session, state, env)
    if cmd == "engines":
        from . import warm
        if rest == ["stop"]:
            print(f"stopped {warm.stop_all(env)} warm engine(s)")
            return 0
        if rest:
            raise Usage("usage: samvada engines [stop]")
        found = warm.running(env)
        if not warm.enabled(env):
            print("warm engines: off ($SAMVADA_WARM)")
        for s_ in found:
            if s_.get("busy"):
                print(f"{'busy':<9}     pid {s_['pid']}  (making a sentence now; {s_['socket']})")
                continue
            print(f"{s_['engine']:<9} {s_['lang']}  pid {s_['pid']}  up {s_['up_s']} s  "
                  f"served {s_['served']}  loaded in {s_['loaded_s']} s  {s_.get('mb', '?')} MB  "
                  f"{s_['model']}")
        if not found:
            print("no warm engine running (each starts with its first sentence and stays; it leaves only after "
                  f"{os.environ.get('SAMVADA_WARM_IDLE', warm.IDLE)} s without one, when memory is short)")
        return 0
    if cmd == "doctor":
        from . import doctor
        if rest:
            raise Usage("usage: samvada doctor")
        return doctor.run(state, env)
    if cmd == "mute":
        state.mute(session, rest[0] if rest else "muted by hand")
        if session:
            pys.muted(env, state.key, True)
        print(_where(state))
        return 0
    if cmd == "unmute":
        state.unmute(session)
        if session:
            pys.muted(env, state.key, False)
        print(_where(state))
        return 0
    if cmd == "online":
        if rest:
            if len(rest) != 1 or rest[0] not in ONLINE_MODES:
                raise Usage(f"usage: samvada [--session] online [{'|'.join(ONLINE_MODES)}]")
            state.set_online(session, rest[0])
            if rest[0] != "off" and not engines.online_available():
                say("edge-tts is not installed; the online mode needs: pip install 'samvada[online]'")
        mode = state.online()
        print(f"online: {mode.value} ({mode.where})")
        return 0
    if cmd == "output":
        if rest:
            if len(rest) != 1 or rest[0] not in OUTPUTS:
                raise Usage(f"usage: samvada [--session] output [{'|'.join(OUTPUTS)}]")
            state.set_output(session, rest[0])
        mode = state.output()
        print(f"output: {mode.value} ({mode.where})")
        return 0
    if cmd == "presence":
        if rest == ["phone"]:
            state.mark_phone()
        elif rest:
            raise Usage("usage: samvada presence [phone]")
        print(_where(state))
        return 0
    try:
        voices = engines.load_voices(env=env)  # after the hooks: a typo in the owner's file
    except engines.VoiceMapError as e:
        if cmd != "voices":
            raise
        say(f"{e}; the picker and the lists use Samvada's own voices meanwhile")
        voices = engines.load_voices(env={**env, "SAMVADA_VOICE_MAP": str(engines.package_map_path())})
    # must not break the agent's turn, only the commands that speak or list
    if cmd == "status":
        print(_where(state))
        _show(state, voices, full=True)
        from . import update
        if newer := update.waiting(state.root):  # only with the switch on: a file of ours, no network
            print(f"update: {newer} is out (installed: {__version__}): samvada update")
        return 0
    if cmd == "take":
        from . import relay
        ask = rest[:1] == ["--ask"]
        if len(rest) != 1 + ask and not (ask and len(rest) == 1):
            raise Usage("usage: samvada take <lang>   (the text on stdin)\n       samvada take --ask [<lang>]")
        here = State(state.root, None)  # nobody's session: the terminal's own message, the global settings
        raw = None if ask else sys.stdin.buffer.read(relay.TEXT_MAX + 1)
        print(relay.take(rest[-1] if len(rest) > ask else "", raw, state=here, voices=voices,
                         decision=where(here, _phone_marks(here)), env=env))
        return 0
    if cmd == "lang":
        return _lang(rest, session, state, voices)
    if cmd == "voices":
        return _voices(rest, voices)
    if session:
        raise Usage("--session goes with mute, unmute, lang, online, output or profile")

    save, wait = None, False
    if cmd == "speak":
        argv = rest
        wait = argv[:1] == ["--wait"]
        if wait:
            argv = argv[1:]
        if argv[:1] == ["--save"]:
            if len(argv) < 2:
                raise Usage("usage: samvada speak --save DIR <lang> \"text\" ...")
            save, argv = Path(argv[1]), argv[2:]
    pairs = _pairs(argv, voices)
    from .agents.hooks import mark_spoke
    mark_spoke(state)  # the agent spoke this turn, whatever is heard (the Stop hook reads it)
    if save is None:  # saving plays nothing, so where the owner is does not matter
        decision = _where(state)
        if not decision.on:
            say(f"silent, {decision.why}")
            if (state.muted() or ("",))[0] == "session":  # a new window or pys: say it again
                pys.muted(env, state.key, True)
            return 0
        if state.output().value == "relay":
            from . import relay
            return relay.send(pairs, state=state, env=env)
    return speak(pairs, state=state, voices=voices, voices_dirs=paths.voices_dirs(env), env=env,
                 save=save, wait=cmd == "speak" and wait)


CONFIG_TEMPLATE = """\
# Your voice overrides. Samvada never writes this file: no command, no `samvada setup`, no
# upgrade. Name only what you change; the rest comes from Samvada's own voices.toml, so a
# later release still fixes it. `samvada config --list` shows each value and where it came from.
#
# model: a file name in a voices folder (`samvada voices` lists them), or a path (~ works).
#
# [en]
# model = "~/voices/en_GB-jenny_dioco-medium.onnx"
#
# [zh.env]
# HF_HUB_OFFLINE = "1"
#
# [de]                    # a new language needs engine, model and online
# engine = "piper"
# model = "de_DE-thorsten-high.onnx"
# online = "de-DE-KatjaNeural"
"""


def _profile(rest: list[str], session: bool, state, env) -> int:
    """`[--session] profile [use <name> | reset | list]`."""
    built = engines.builtin_profiles()
    if rest[:1] == ["use"] and len(rest) == 2:
        name = rest[1]
        if not engines.PROFILE_NAME.match(name):
            raise Usage(f"a profile name is letters, digits, . _ - (at most 32): {name}")
        state.set_profile(session, name)
        if name not in built and name not in engines.own_profiles(env):
            print(f"{name} is a new profile: `samvada voices pick` fills it "
                  f"({paths.profiles_dir(env) / (name + '.toml')})")
    elif rest == ["reset"]:
        state.reset_profile(session)
    elif rest not in ([], ["list"]):
        raise Usage("usage: samvada [--session] profile [use <name> | reset | list]")
    name, where = engines.active_profile(env)
    print(f"profile: {name} ({where})")
    own = engines.own_profiles(env)
    for n in sorted(set(built) | set(own)):
        kinds = ([("built in" if built[n] else "built in: the package's defaults")] if n in built else [])
        if n in own:
            kinds.append(f"yours: {paths.profile_file(n, env)}")
        print(f"  {'●' if n == name else ' '} {n:<12} {'; '.join(kinds)}")
    voices = engines.load_voices(env=env)
    for line in engines.SKIPPED:
        print(f"  note: {line}; the package's own voice speaks")
    return 0


def _config(rest: list[str], env) -> int:
    """`config [--list|-l]`: every voice key, its value and its layer; `config --init`."""
    own = paths.owner_voices_file(env)
    if rest == ["--init"]:
        if own.exists():
            print(f"{own} exists; left as it is")
            return 0
        own.parent.mkdir(parents=True, exist_ok=True)
        own.write_text(CONFIG_TEMPLATE, encoding="utf-8")
        print(f"wrote {own} (all commented out; edit it by hand)")
        return 0
    if rest not in ([], ["--list"], ["-l"]):
        raise Usage("usage: samvada config [--list|-l] | --init")
    voices = engines.load_voices(env=env)
    files = {name: f for name, f in engines.layers(env)}
    print(f"{'voice':<6} {'key':<16} {'value':<40} from")
    for lang, v in voices.items():
        rows = [("engine", v.engine), ("model", v.model), ("online", v.online)]
        rows += [(f"env.{k}", val) for k, val in v.env.items()]
        for key, value in rows:
            layer = v.origin.get(key, "default")
            where_ = f" ({files[layer]})" if files.get(layer) else ""
            print(f"{lang:<6} {key:<16} {value:<40} {layer}{where_}")
    print("files (highest first):")
    if "map" in files:
        print(f"  {files['map']} ($SAMVADA_VOICE_MAP, the whole map; the others are not read)")
    pname, pwhere = engines.active_profile(env)
    pfile = paths.profile_file(pname, env)
    built = engines.builtin_profiles().get(pname)
    for f, what in ((own, "yours, by hand"), (pfile, f"profile {pname} ({pwhere}), yours")):
        print(f"  {f} ({what}; {'read' if f in files.values() else 'none' if not f.exists() else 'not read'})")
    if built is not None:
        print(f"  {built} (profile {pname}, built in)")
    for line in engines.SKIPPED:
        print(f"  note: {line}; the package's own voice speaks")
    print("  samvada's own voices.toml (the defaults)")
    return 0


def lock_packs(lock) -> list[str]:
    return sorted({f.pack for f in lock.files})


def _family(args: list[str], flag: str, lock) -> dict[str, str]:
    """The packs `voices add <lang>...` means, each with the language typed for it: Kokoro's
    where it speaks the language, else the language's own. --piper and --kokoro say which; so
    does an installed samvada-voice-<lang> package (Piper's). A pack's own name is itself."""
    out: dict[str, str] = {}
    for arg in args:
        kokoro = None if arg.endswith("-kokoro") else packs.kokoro_pack(arg, lock)
        if flag == " --kokoro" and not arg.endswith("-kokoro") and not kokoro:
            raise Usage(f"no Kokoro pack for {arg} (Kokoro packs: "
                        f"{' '.join(p for p in lock_packs(lock) if p.endswith('-kokoro'))})")
        boxed = not flag and voicepkg.find(arg) and not (kokoro and voicepkg.find(kokoro))
        out.setdefault(arg if flag == " --piper" or not kokoro or boxed else kokoro, arg)
    return out


def _voices_urls(args: list[str], lock, home: Path, engine_mode: str, engine_of, again: str) -> int:
    """The URL mode: what to download by hand, and how to install it; nothing is downloaded."""
    print("samvada: the URL mode, nothing is downloaded. Put these files in one folder "
          "(any names; one of each pack's choices is enough):")
    todo_engines = []
    for lang in args:
        try:
            for line in packs.urls(lang, lock, home, os.environ):
                print(line)
        except packs.PackError as e:
            say(f"{lang}: {e}")
            return 1
        engine = engine_of(lang)
        if engine_mode != "never" and engines.engine_where(engine) in ("missing", "stale", "broken") \
                and engine not in todo_engines:
            todo_engines.append(engine)
    print("then install them, with no network:")
    print(f"  {again} --from <folder>")
    for engine in todo_engines:
        for line in packs.engine_lines(engine, again):
            print(line)
    return 0


def _voices(rest: list[str], voices: dict) -> int:
    lock = packs.load_lock()
    home = paths.install_voices_dir()
    sub, args = (rest[0], rest[1:]) if rest else ("list", [])
    if sub == "pick":
        if any(a in ("-h", "--help") for a in args):
            print(VOICES_USAGE)
            return 0
        from . import pick
        return pick.main(args, voices)
    if sub in ("-h", "--help", "help"):
        print(VOICES_USAGE)
        return 0
    engine_mode = "auto"
    mode = os.environ.get("SAMVADA_DOWNLOAD", "").lower() or "auto"
    if sub == "add" and mode not in ("auto", "urls"):  # only add downloads
        raise Usage(f"SAMVADA_DOWNLOAD={mode}: one of auto, urls")
    if "--urls" in args:
        args = [a for a in args if a != "--urls"]
        mode = "urls"
    source = None
    if "--from" in args:
        i = args.index("--from")
        if i + 1 >= len(args):
            raise Usage("--from <folder>")
        source = Path(args[i + 1]).expanduser()
        del args[i:i + 2]
    if source is not None and mode == "urls":
        raise Usage("--urls prints what --from installs: one or the other")
    out_zip = None
    if sub == "pack" and "-o" in args:
        i = args.index("-o")
        if i + 1 >= len(args):
            raise Usage("-o <file>")
        out_zip = Path(args[i + 1]).expanduser()
        del args[i:i + 2]
    flags = sorted({a for a in args if a in ("--kokoro", "--piper")})
    if len(flags) > 1:
        raise Usage("--kokoro or --piper: one of them")
    flag = f" {flags[0]}" if flags else ""
    args = [a for a in args if a not in flags]
    if "--engine" in args:
        i = args.index("--engine")
        if i + 1 >= len(args) or args[i + 1] not in ("auto", "always", "never"):
            raise Usage("--engine auto|always|never")
        engine_mode = args[i + 1]
        del args[i:i + 2]
    unknown = [l for l in args if l not in voices and l not in lock_packs(lock)]
    if unknown:
        raise Usage(f"unknown language {unknown[0]} (one of: {' '.join(voices)})")

    mine = packs.installed(home)  # every pack `voices add` put there, Kokoro's too

    def present(p: str) -> bool:  # put there another way (by hand, an older Samvada)
        return any((home / f.dest).exists() for f in lock.pack(p))

    def here(lang: str, shared: bool = False) -> str:
        """The installed pack a language's name means: its own, or Kokoro's when only that is
        there (shared: also another language's pack it speaks with, fr with en-kokoro)."""
        k = packs.kokoro_pack(lang, lock)
        if not k or not (shared or k == f"{lang}-kokoro") or lang in mine or present(lang):
            return lang
        return k if k in mine or present(k) else lang

    if sub == "list" and not args:
        dirs = paths.voices_dirs()
        for lang, voice in voices.items():
            kokoro = packs.kokoro_pack(lang, lock)
            if kokoro == f"{lang}-kokoro":
                models = [f.dest for f in lock.pack(kokoro) if f.dest.endswith(".onnx")]
                fhome = next((d for d in dirs if all((d / m).is_file() for m in models)), None)
                print(f"{kokoro}  {'installed in ' + str(fhome) if fhome else 'not installed'}  "
                      f"({packs.sizes_line(lock, kokoro)})  engine kokoro: "
                      f"{engines.engine_where('kokoro')}  (add: samvada voices add {lang})")
            if kokoro and voice.engine == "kokoro":  # this row is the language's own pack
                voice = engines.default_voice(lang) or voice
            found = engines.voice_home(voice, dirs)
            where_ = f"installed in {found}" if found else "not installed"
            pkg = voicepkg.find(lang)
            boxed = ""
            if pkg:
                gaps = pkg.missing()
                boxed = f"  package {pkg.name} {pkg.version}" + (
                    f" (incomplete: {' '.join(gaps)} missing)" if gaps else
                    "" if pkg.complete(lock.pack(lang)) else " (differs from voices.lock)")
            print(f"{lang}  {where_}  ({packs.sizes_line(lock, lang)})  "
                  f"engine {voice.engine}: {engines.engine_where(voice.engine)}{boxed}"
                  + (f"  (add: samvada voices add {lang} --piper)" if kokoro else ""))
        print(f"install folder: {home}")
        return 0
    pack_file = source is not None and voicepack.is_pack(source)
    todo: dict[str, str] = {}  # pack -> as typed
    if sub == "add" and pack_file and not flag:
        with zipfile.ZipFile(source) as z:  # what it holds decides: all of it, or of these languages
            held = list(json.loads(z.read(voicepack.MANIFEST).decode("utf-8")).get("packs", {}))
        todo = {p: p for p in held} if not args else {
            p: a for a in args for p in (a, packs.kokoro_pack(a, lock)) if p in held}
    if sub == "pack" and args:
        names = list(dict.fromkeys(here(l, shared=True) for l in args)) if not flag else \
            list(_family(args, flag, lock))
        out = out_zip or Path.cwd() / voicepack.default_name(names)
        print(f"samvada: packing {' '.join(names)} from {home}")
        try:
            voicepack.pack(names, lock, home, out)
        except packs.PackError as e:
            say(str(e))
            return 1
        print(f"{out} ({packs.mb(out.stat().st_size)}): on the other side,"
              f" samvada voices add --from {out.name}")
        return 0
    if sub == "add" and (args or todo):
        typed = todo or _family(args, flag, lock)
        again = f"samvada voices add {' '.join(args or typed)}{flag}"  # what to run next, as typed
        args = list(typed)

        def engine_of(lang: str) -> str:
            return "kokoro" if lang.endswith("-kokoro") else engines.default_engine(lang)

        if mode == "urls":
            return _voices_urls(args, lock, home, engine_mode, engine_of, again)
        total = sum(lock.size(l) for l in args)
        dl = None
        if source is not None:
            try:
                dl = voicepack.VoicePack(source, home) if pack_file else packs.Downloads(source)
            except packs.PackError as e:
                say(str(e))
                return 1
            print(f"samvada: installing {' '.join(args)} into {home} from {source}, no network")
        else:
            print(f"samvada: installing {' '.join(args)} into {home} (up to {packs.mb(total)})")
            if not flag and any(p != l and p.endswith("-kokoro") for p, l in typed.items()):
                print("  Kokoro is the default voice; --piper installs the smaller Piper one")
        status, failed, later = 0, [], []
        for lang in args:
            try:
                if dl is not None:
                    got = packs.add_from(lang, lock, home, dl, os.environ)
                else:
                    got = packs.add(lang, lock, home, os.environ)
                print(f"{lang}: {'installed' if got else 'already installed'}, verified")
                engine = engine_of(lang)
                where_ = engines.engine_where(engine)
                if dl is not None and where_ in ("missing", "stale", "broken") and engine_mode == "auto":
                    if engine not in later:  # --from never reaches the network by itself
                        later.append(engine)
                elif where_ != "samvada" and (engine_mode == "always" or (
                        engine_mode == "auto" and where_ in ("missing", "stale", "broken"))):
                    packs.install_engine(engine, paths.engines_dir())
                    print(f"{lang}: engine {engine} installed in {paths.engines_dir() / engine}")
            except packs.Missing as e:
                say(f"{lang}: {len(e.files)} file(s) not in {source}; nothing installed for {lang}. "
                    f"Download them, into that folder:")
                for line in packs.url_lines(lang, lock, e.files, os.environ):
                    print(line)
                status = 1
            except packs.DownloadError as e:
                say(f"{lang}: {e}")
                failed.append(typed[lang])
                status = 1
            except packs.PackError as e:
                say(f"{lang}: {e}")
                status = 1
        if dl is not None:
            dl.close()
            for p in dl.wrong():
                say(f"ignored {p.name}: its size is a pinned file's, its sha256 is not "
                    "(another version, or a broken download)")
            for engine in later:
                for line in packs.engine_lines(engine, again):
                    print(line)
        if failed:
            say(download_hint(failed, flag))
        alone = [l for l in dict.fromkeys(typed.values())
                 if l in voices and engines.backup_cmd(voices[l], paths.voices_dirs())]
        if alone:
            print(f"  no backup voice for {' '.join(alone)}: if Kokoro fails there is silence; a smaller one "
                  f"to stand in: samvada voices add {' '.join(alone)} --piper")
        return status
    if sub == "verify":
        status = 0
        extra = [p for p in lock_packs(lock) if p not in voices and (p in mine or present(p))]
        for lang in [here(l) for l in args] or list(voices) + extra:
            recorded = lang in mine
            if not recorded and not present(lang):
                print(f"{lang}: not installed in {home}; not verified")
                continue
            problems = packs.verify(lang, lock, home)
            note = "" if recorded else " (not recorded as installed by samvada)"
            print(f"{lang}: " + ("verified" if not problems else "; ".join(problems)) + note)
            status |= bool(problems)
        return status
    if sub == "remove" and args:
        for lang in [here(l) for l in args]:
            kept = packs.remove(lang, lock, home)
            print(f"{lang}: removed from {home}" + (f"; kept in {kept}" if kept else ""))
        return 0
    raise Usage(VOICES_USAGE)


def _safe_streams() -> None:
    """Never die on our own output: a Windows console or pipe is often cp1252 or cp936, which
    have no "←" or emoji. A pipe (an agent, a hook, a log) gets UTF-8, whatever the locale; a
    terminal keeps its own encoding. What a stream cannot show is replaced; the work goes on."""
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream.isatty():
                stream.reconfigure(errors="replace")
            else:
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def _after() -> None:
    """The one line about a newer release, with the owner's switch on (update.py); never an error."""
    try:
        from . import update
        update.after(paths.state_dir(os.environ))
    except (OSError, ValueError, TypeError):
        pass


def main(argv: list[str] | None = None) -> int:
    _safe_streams()
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        code = run(argv)
        if argv[:1] not in (["update"], ["hook"], ["status"], ["take"], ["term"]):
            _after()
        return code
    except Usage as e:
        print(f"samvada: {e}", file=sys.stderr)
        return 2
    except LookupError as e:
        say(str(e))
        return 2


if __name__ == "__main__":
    sys.exit(main())
