"""The voice message: a text the terminal at the user's end speaks, for a computer nobody sits at.

Two ends. `send` prints the message to this session's terminal (output mode `relay`); it travels through ssh like any
output. `take` is what a terminal that understands it calls on the user's computer: the text on stdin, one word back.

    ESC ] 729 ; l=en:i=a1:r=1 ; <text, UTF-8 in base64> ESC \\        l language, i id, r=1 please answer, m=1 more pieces follow
    ESC ] 729 ; a=?:i=a1:l=en ESC \\                                 "can you speak?"
    ESC ] 729 ; a=r:i=a1:s=ok ESC \\                                 the answer: ok off mute lang full bad

A piece stays under 640 bytes: GNU screen shows the rest of a longer one. The answer comes in as if typed, so Samvada asks
only on a terminal it has to itself, or through pys, which keeps the answer. In an agent's terminal it would land in the
agent's input line: there the message is sent and not confirmed. The mode never changes by itself.
"""

from __future__ import annotations

import base64
import json
import os
import re
import secrets
import select
import shutil
import subprocess
import sys
import time
from collections.abc import Mapping
from pathlib import Path

from . import engines, packs, paths, playq, system
from .speak import say, speak
from .state import State

TEXT_MAX = 2048     # bytes of text in one message; a longer one is refused, never cut
PIECE_TEXT = 384    # bytes of text in one piece: 512 in base64
ANSWER_WAIT = 2.0   # seconds
WAITING_MAX = 8     # messages taken and not yet heard
CONTROLS = re.compile(r"[\x00-\x1f\x7f-\x9f]+")
WORDS = {"off": "not allowed at the other end", "mute": "muted there, or its screen is locked",
         "lang": "no voice there for this language, or it is off", "full": "too many messages wait there",
         "bad": "the other end refused the message", None: "no answer"}


# -- sending ---------------------------------------------------------------------------------

def osc(marks: str, data: str = "") -> bytes:
    return f"\x1b]729;{marks}{';' + data if data else ''}\x1b\\".encode("ascii")


def pieces(lang: str, text: str, ident: str, ask: bool) -> list[bytes]:
    raw = text.encode("utf-8")
    cut = [raw[i:i + PIECE_TEXT] for i in range(0, len(raw), PIECE_TEXT)]
    return [osc(f"l={lang}:i={ident}" + (":r=1" if ask else "") + (":m=1" if n < len(cut) else ""),
                base64.b64encode(part).decode("ascii")) for n, part in enumerate(cut, 1)]


def wrap(piece: bytes, env: Mapping[str, str]) -> bytes:
    """tmux and GNU screen drop what they don't know, but carry it in their own envelope (tmux: with allow-passthrough on)."""
    if env.get("TMUX"):
        return b"\x1bPtmux;" + piece.replace(b"\x1b", b"\x1b\x1b") + b"\x1b\\"
    if env.get("STY"):
        return b"\x1bP" + piece[:-2] + b"\x07\x1b\\"
    return piece


def _write(fd: int, data: bytes) -> None:
    while data:
        data = data[os.write(fd, data):]  # one write a piece: the kernel does not mix it with another program's


def _of_an_agent(env: Mapping[str, str]) -> bool:
    return any(k == "CLAUDECODE" or k.startswith(("CLAUDE_CODE_", "CODEX_")) for k in env)


def _parents_tty() -> str | None:
    """The terminal of the nearest parent that has one (an agent's shell has none itself)."""
    try:
        out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,tty="], stdin=subprocess.DEVNULL, capture_output=True,
                             text=True, encoding="utf-8", errors="replace", timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    table = {p[0]: p[1:] for p in (line.split() for line in out.splitlines()) if len(p) == 3}
    pid, seen = str(os.getppid()), set()
    while pid in table and pid not in seen:
        seen.add(pid)
        pid, tty = table[pid]
        if tty.strip("?-") and os.path.exists("/dev/" + tty):
            return "/dev/" + tty
    return None


def _open(env: Mapping[str, str]) -> tuple[int, bool] | None:
    """(fd, own): this session's terminal, and whether this command has it to itself, so that an answer comes here."""
    flags = os.O_RDWR | getattr(os, "O_NOCTTY", 0)
    try:
        fd = os.open("/dev/tty", flags)
    except OSError:
        name = _parents_tty()
        try:
            return (os.open(name, flags), False) if name else None
        except OSError:
            return None
    try:
        front = os.tcgetpgrp(fd) == os.getpgrp()
    except OSError:
        front = False
    return fd, front and not _of_an_agent(env)


def _answer(fd: int, ident: str, send: list[bytes]) -> str | None:
    """Send, and read the answer to `ident` from our own terminal; None when none came in time."""
    import termios
    import tty
    old = termios.tcgetattr(fd)
    tty.setraw(fd)
    got, state, want = b"", None, re.compile(rb"\x1b\]729;a=r:i=" + ident.encode("ascii") + rb":s=([a-z]+)(?:\x1b\\|\x07)")
    try:
        for piece in send:
            _write(fd, piece)
        end = time.monotonic() + ANSWER_WAIT
        while state is None and (left := end - time.monotonic()) > 0:
            if select.select([fd], [], [], left)[0]:
                got += os.read(fd, 4096)
                if m := want.search(got):
                    state = m[1].decode("ascii")
    finally:
        termios.tcsetattr(fd, termios.TCSANOW if state else termios.TCSAFLUSH, old)
    return state


def _pys_voice(env: Mapping[str, str]) -> dict | None:
    """What pys says of this window's voice: {"allowed", "ask"}; {} for a pys that has no such thing; None when it can't tell."""
    exe = shutil.which("pys", path=env.get("PATH"))
    if exe is None:
        return None
    try:
        r = subprocess.run([exe, "ls", "--json"], env=dict(env), stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=5)
        windows = json.loads(r.stdout)["windows"]
        return next((w.get("voice") or {} for w in windows if str(w.get("wid")) == env["PYS_WINDOW"]), None)
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError, AttributeError):
        return None


def _ask_pys(fd: int, lang: str, env: Mapping[str, str]) -> str | None:
    """Ask through pys, which keeps the answer and types nothing: ok, or why nobody will speak."""
    if shutil.which("pys", path=env.get("PATH")) is None:
        return "this is a pys window, but the pys command is not on PATH"
    voice = _pys_voice(env)
    if voice is None:
        return "pys does not answer"
    if "allowed" not in voice:
        return "this pys does not pass the voice on yet: pys update"
    if not voice["allowed"]:
        return "pys does not let this window speak; the user allows it: pys voice allow"
    ident = "q" + secrets.token_hex(4)
    _write(fd, osc(f"a=?:i={ident}:l={lang}"))
    end = time.monotonic() + ANSWER_WAIT + 0.5  # pys itself waits so long for the terminal
    while time.monotonic() < end:
        ask = (_pys_voice(env) or {}).get("ask") or {}
        if ask.get("id") == ident and ask.get("state"):
            if ask["state"] == "off" and ask.get("from") == "pys":
                return "no terminal is attached to pys"
            return "ok" if ask["state"] == "ok" else WORDS.get(ask["state"], ask["state"])
        time.sleep(0.1)
    return WORDS[None]


def send(pairs: list[tuple[str, str]], *, state: State, env: Mapping[str, str] = os.environ) -> int:
    """Send each text to the terminal at the user's end. 0: sent, or silent by the other end's decision; 1: nobody spoke."""
    if sys.platform == "win32":
        say("relay: not possible from Windows yet; nobody spoke (samvada output inline)")
        return 1
    found = _open(env)
    if found is None:
        say("relay: this session has no terminal to send it through; nobody spoke")
        return 1
    fd, own = found
    through_pys = bool(env.get("PYS_WINDOW"))
    own = own and not (env.get("TMUX") or env.get("STY"))  # they may keep the answer to themselves
    status, sent = 0, []
    try:
        for lang, text in pairs:
            text = CONTROLS.sub(" ", text).strip()
            if state.lang(lang).value == "off":
                say(f"skipped {lang}({state.lang(lang).where})")
                continue
            if not text or len(text.encode("utf-8")) > TEXT_MAX:
                say(f"relay: {lang}: {'empty' if not text else f'longer than {TEXT_MAX} bytes'}, not sent")
                status = 1
                continue
            ident = secrets.token_hex(4)
            if through_pys:
                got = _ask_pys(fd, lang, env)
                if got == "ok":
                    for piece in pieces(lang, text, ident, False):
                        _write(fd, piece)
            elif own:
                got = _answer(fd, ident, pieces(lang, text, ident, True))
                got = got if got == "ok" else WORDS.get(got, got)
            else:
                for piece in pieces(lang, text, ident, False):
                    _write(fd, wrap(piece, env))
                got = "ok"
            if got == "ok":
                sent.append(lang)
                continue
            say(f"relay: {lang}: {got}; nobody spoke")
            if got != WORDS["mute"]:
                status = 1
            if got not in (WORDS["lang"], WORDS["bad"]):
                break  # the same for every language that follows
    except OSError as e:
        say(f"relay: the terminal could not be written ({e.strerror}); nobody spoke")
        status = 1
    finally:
        os.close(fd)
    if sent:
        say(f"relayed {' '.join(sent)}" + ("" if through_pys or own else ", not confirmed (the answer can't be read here)"))
    return status


# -- taking ----------------------------------------------------------------------------------

def _tickets(d: Path, env: Mapping[str, str]) -> list[Path]:
    """The messages taken and not yet spoken, oldest first; one whose speaker was killed goes away with its age."""
    out = []
    for f in sorted(d.glob("t*")):
        try:
            if time.time() - f.stat().st_mtime > playq.max_wait(env) + 60:
                f.unlink(missing_ok=True)
            else:
                out.append(f)
        except OSError:
            pass
    return out


def _waiting(d: Path, env: Mapping[str, str]) -> int:
    from .warm import runtime_dir
    r = runtime_dir(env)
    return len(_tickets(d, env)) + (len(list(r.glob("msg.*"))) if r else 0)


def _can(lang: str, state: State, voices: dict, env: Mapping[str, str]) -> bool:
    if lang not in voices or state.lang(lang).value == "off":
        return False
    voice, dirs = voices[lang], paths.voices_dirs(env)
    if voice.engine == "system" and state.online(env).value == "off":
        return engines.usable_home(voice, dirs, env) is not None and system.speaks(lang, voice.model)
    if state.online(env).value != "off" or engines.has_pack(voice, dirs) or engines.usable_home(voice.fallback, dirs, env):
        return True
    try:
        return packs.from_package(lang, packs.load_lock(), env) is not None
    except (packs.PackError, OSError):
        return False


def take(lang: str, raw: bytes | None, *, state: State, voices: dict, decision, env: Mapping[str, str] = os.environ) -> str:
    """A message arrived at the terminal the user sits at (raw None: only a question). The word for the answer; with "ok" a
    process of its own speaks it, in its turn, on this computer: a message taken is never sent on."""
    lang = lang.split("-")[0].lower()
    text = ""
    if raw is not None:
        try:
            text = CONTROLS.sub(" ", raw.decode("utf-8")).strip()
        except UnicodeDecodeError:
            return "bad"
        if not text or len(raw) > TEXT_MAX:
            return "bad"
    if not decision.on:
        return "mute"
    if (lang or raw is not None) and not _can(lang, state, voices, env):
        return "lang"
    d = paths.state_dir(env) / "take"
    d.mkdir(parents=True, exist_ok=True)
    if _waiting(d, env) >= WAITING_MAX:
        return "full"
    if raw is None:
        return "ok"
    ticket = d / f"t{time.time_ns():020d}-{os.getpid()}"
    ticket.write_text("", encoding="utf-8")
    how = ({"creationflags": 0x08000000 | 0x00000200} if sys.platform == "win32"  # CREATE_NO_WINDOW, a group of its own
           else {"start_new_session": True})
    child_env = {**env, "PYTHONUTF8": "1", "SAMVADA_OUTPUT": "inline"}
    try:
        with open(d / "log", "wb") as log:  # the last message's complaints, never its text
            child = subprocess.Popen([sys.executable, "-m", "samvada.relay", lang, str(ticket)], env=child_env,
                                     stdin=subprocess.PIPE, stdout=log, stderr=log, **how)
        child.stdin.write(text.encode("utf-8"))
        child.stdin.close()
    except OSError:
        ticket.unlink(missing_ok=True)
        return "off"
    return "ok"


def main(argv: list[str]) -> int:
    """The speaker `take` starts: python -m samvada.relay <lang> <ticket>, the text on stdin."""
    lang, ticket = argv[0], Path(argv[1])
    env = os.environ
    try:
        text = sys.stdin.buffer.read().decode("utf-8")
        end = time.time() + playq.max_wait(env)
        while any(t.name < ticket.name for t in _tickets(ticket.parent, env)):  # in the order they came
            if time.time() > end:
                say("dropped, its turn did not come")
                return 3
            time.sleep(0.05)
        voices = engines.load_voices(env=env)
        return speak([(lang, text)], state=State(paths.state_dir(env), None), voices=voices,
                     voices_dirs=paths.voices_dirs(env), env=env)
    finally:
        ticket.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
