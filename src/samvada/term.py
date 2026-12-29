"""A terminal that speaks: run a command (ssh) and let this computer say the voice messages in its output (relay.py).

`samvada term ssh <host>` is the command, `run` the function behind it. A program that has the bytes itself (a terminal,
another client) takes the two parts: `Filter` cuts the messages out of a stream, `Listener` answers and speaks them.

    flt, listener = Filter(), Listener(answer=write_to_the_program)
    shown, pieces = flt.feed(data)          # `shown` goes to the screen
    for piece in pieces:
        listener.take(piece)

Cut them out before the screen parses the rest: a message written from an agent's shell can land inside a sequence of the
agent's own, which is whole again without it. Whoever feeds a Listener has the user's permission: any file can print a message.
"""

from __future__ import annotations

import base64
import binascii
import os
import queue
import re
import select
import shutil
import signal
import sys
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path

from . import engines, paths, relay
from .presence import where
from .speak import say
from .state import State

START = b"\x1b]729;"
END = re.compile(rb"\x07|\x1b\\")
PIECE_MAX = 640
OPEN_MAX = 8  # messages whose last piece has not come yet
MARKS = re.compile(rb"[a-z]+=[A-Za-z0-9_.?-]+(:[a-z]+=[A-Za-z0-9_.?-]+)*\Z")
LANG = re.compile(r"[a-z]{2,3}(-[A-Za-z0-9]+)*\Z")
VOICES = ("samvada", "system")


class Filter:
    """Splits a byte stream into what the screen gets and the voice messages in it, wherever the reads cut it."""

    def __init__(self) -> None:
        self.held = b""
        self.dropping = False  # inside a piece that is too long, until its end

    def feed(self, data: bytes) -> tuple[bytes, list[bytes | None]]:
        """(bytes for the screen, [piece, ...]); a piece is None when it was too long."""
        data, self.held = self.held + data, b""
        shown, pieces = [], []
        while data:
            if not self.dropping:
                at = data.find(START)
                if at < 0:
                    keep = next((n for n in range(len(START) - 1, 0, -1) if data.endswith(START[:n])), 0)
                    shown.append(data[:len(data) - keep])
                    self.held = data[len(data) - keep:]
                    break
                shown.append(data[:at])
                data = data[at:]
            end = END.search(data, 0 if self.dropping else len(START))
            if end:
                whole = data[:end.end()]
                long = self.dropping or len(whole) > PIECE_MAX
                pieces.append(None if long else whole[len(START):end.start() - end.end()])
                data, self.dropping = data[end.end():], False
            elif self.dropping or len(data) > PIECE_MAX:
                self.dropping, self.held = True, b"\x1b" if data.endswith(b"\x1b") else b""
                break
            else:
                self.held = data
                break
        return b"".join(shown), pieces

    def waiting(self) -> bool:
        """The start of what may become a message is held back; when nothing follows soon, `flush` gives it to the screen."""
        return bool(self.held) and not self.dropping and not self.held.startswith(START)

    def flush(self) -> bytes:
        if not self.waiting():
            return b""
        out, self.held = self.held, b""
        return out


class Listener:
    """Answers voice messages and has this computer speak them, in the order they came, with the global mute, languages and
    voices. `answer` writes bytes to the program that asked; it is called from a thread of the listener's."""

    def __init__(self, answer: Callable[[bytes], None], env: Mapping[str, str] | None = None,
                 log: Callable[[str], None] = lambda line: None):
        self.answer, self.log = answer, log
        self.env = dict(os.environ if env is None else env)
        self.parts: dict[str, bytes] = {}
        self.jobs: queue.Queue = queue.Queue()
        self.thread = threading.Thread(target=self._work, daemon=True)
        self.thread.start()

    def take(self, piece: bytes | None) -> None:
        """One piece out of the stream; returns at once."""
        if piece is None:
            return self.log("bad: a piece that is too long")
        marks, _, data = piece.partition(b";")
        if not MARKS.match(marks):
            return self.log("bad: marks")
        m = dict(x.split("=", 1) for x in marks.decode("ascii").split(":"))
        ident, lang = m.get("i", "")[:32], m.get("l", "")
        if m.get("a") == "r":
            return None  # an answer: nothing for us
        ask = "r" in m or m.get("a") == "?"
        if (lang and not LANG.match(lang)) or (not lang and m.get("a") != "?"):
            return self._say(ident, ask, "bad")
        if m.get("a") == "?":
            return self.jobs.put((ident, True, lang, None))
        try:
            text = self.parts.pop(ident, b"") + base64.b64decode(data, validate=True)
        except binascii.Error:
            return self._say(ident, ask, "bad")
        if len(text) > relay.TEXT_MAX or (m.get("m") == "1" and len(self.parts) >= OPEN_MAX):
            return self._say(ident, ask, "bad")
        if m.get("m") == "1":
            self.parts[ident] = text
            return None
        return self.jobs.put((ident, ask, lang, text))

    def close(self, wait: float = 5.0) -> None:
        """No more pieces: what came is still handed on to be spoken."""
        self.jobs.put(None)
        self.thread.join(wait)

    def _say(self, ident: str, ask: bool, word: str) -> None:
        self.log(f"{word}: message {ident or '-'}")
        if ask:  # the id and one of our words, never the text: an answer arrives as if typed
            self.answer(relay.osc(f"a=r:i={ident or '-'}:s={word}"))

    def _word(self, lang: str, text: bytes | None) -> str:
        try:
            state = State(paths.state_dir(self.env), None)
            decision = where(state, [state.root / "presence" / "phone"], self.env)
            return relay.take(lang, text, state=state, voices=engines.load_voices(env=self.env), decision=decision, env=self.env)
        except (OSError, LookupError, ValueError) as e:
            self.log(f"{type(e).__name__}: {e}")
            return "off"

    def _work(self) -> None:
        while (job := self.jobs.get()) is not None:
            ident, ask, lang, text = job
            try:
                self._say(ident, ask, self._word(lang, text))
            except OSError:  # the program is gone
                pass


def voice_env(voice: str, env: Mapping[str, str]) -> dict[str, str]:
    """The environment that makes a Listener speak with this voice: the user's own settings, or the system's voices alone."""
    if voice not in VOICES:
        raise ValueError(f"unknown voice {voice} (one of: {', '.join(VOICES)})")
    if voice == "samvada":
        return dict(env)
    return {**env, "SAMVADA_VOICE_MAP": str(engines.builtin_profiles()["system"])}  # it stands alone: nothing else steps in


def _write(fd: int, data: bytes) -> None:
    while data:
        data = data[os.write(fd, data):]


def _unix(command: list[str], env: Mapping[str, str], speak_env: Mapping[str, str], log: Callable[[str], None]) -> int:
    import fcntl
    import pty
    import termios
    import tty

    pid, fd = pty.fork()
    if pid == 0:
        try:
            os.execvpe(command[0], command, dict(env))
        except OSError as e:
            os.write(2, f"samvada: {command[0]}: {e.strerror}\n".encode())
        os._exit(127)

    def size(*_) -> None:
        try:
            fcntl.ioctl(fd, termios.TIOCSWINSZ, fcntl.ioctl(0, termios.TIOCGWINSZ, b"\0" * 8))
        except OSError:  # our input is no terminal
            pass

    def stop(number, _frame) -> None:
        raise SystemExit(128 + number)

    lock = threading.Lock()

    def type_in(data: bytes) -> None:
        with lock:
            _write(fd, data)

    old = termios.tcgetattr(0) if os.isatty(0) else None
    flt, listener, inputs = Filter(), Listener(type_in, speak_env, log), [fd, 0]
    signal.signal(signal.SIGWINCH, size)
    for s in (signal.SIGTERM, signal.SIGHUP):  # give the terminal back also then
        signal.signal(s, stop)
    size()
    try:
        if old:
            tty.setraw(0)
        while True:
            ready = select.select(inputs, [], [], 0.05 if flt.waiting() else None)[0]
            if not ready:
                _write(1, flt.flush())
            if fd in ready:
                try:
                    data = os.read(fd, 65536)
                except OSError:  # Linux: the command ended
                    data = b""
                if not data:
                    break
                shown, pieces = flt.feed(data)
                _write(1, shown)
                for piece in pieces:
                    listener.take(piece)
            if 0 in ready:
                data = os.read(0, 65536)
                if not data:
                    inputs.remove(0)
                type_in(data or b"\x04")  # the end of a piped input: Ctrl+D
        _write(1, flt.flush())
    finally:
        if old:
            termios.tcsetattr(0, termios.TCSADRAIN, old)
        listener.close()
        os.close(fd)
    return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) % 256


def typed(data: bytes) -> bytes:
    """Windows: bytes as key presses (win32 input mode). Its pseudo console drops an answer typed as it is. Each is 16 bytes:
    Windows before 11 reads 256 at a time and loses a sequence that such a read cuts."""
    units = data.decode("utf-8").encode("utf-16-le")
    return b"".join(b"\x1b[0;;%05d;1;;1_" % int.from_bytes(units[i:i + 2], "little") for i in range(0, len(units), 2))


def _windows(command: list[str], env: Mapping[str, str], speak_env: Mapping[str, str], log: Callable[[str], None]) -> int:
    from . import conpty

    screen = conpty.Screen()
    cols, rows = screen.size() or (80, 25)
    path = next((v for k, v in env.items() if k.upper() == "PATH"), None)
    try:
        child = conpty.Command([shutil.which(command[0], path=path) or command[0], *command[1:]], env, cols, rows)
    except OSError as e:
        say(f"{command[0]}: {e.strerror or e}")
        return 127
    lock, output, code = threading.Lock(), queue.Queue(), []

    def type_in(data: bytes) -> None:
        with lock:
            child.write(data)

    def keys() -> None:
        try:
            while data := screen.read():
                type_in(data)
            type_in(b"\x04")  # the end of a piped input: Ctrl+D
        except OSError:  # the command ended
            pass

    def show() -> None:
        while data := child.read():
            output.put(data)
        output.put(b"")

    def follow_size() -> None:  # Windows sends no signal for it
        old = (cols, rows)
        while not code:
            new = screen.size()
            if new and new != old:
                child.resize(*new)
                old = new
            time.sleep(0.25)

    flt, listener = Filter(), Listener(lambda data: type_in(typed(data)), speak_env, log)
    with screen:
        for f in (keys, show, follow_size):
            threading.Thread(target=f, daemon=True).start()
        end = threading.Thread(target=lambda: code.append(child.wait()), daemon=True)
        end.start()
        while True:
            try:
                data = output.get(timeout=0.05 if flt.waiting() else None)
            except queue.Empty:
                screen.write(flt.flush())
                continue
            if not data:
                break
            shown, pieces = flt.feed(data)
            screen.write(shown)
            for piece in pieces:
                listener.take(piece)
        screen.write(flt.flush())
    end.join()
    listener.close()
    return code[0]


def run(command: list[str], *, voice: str = "samvada", env: Mapping[str, str] = os.environ,
        log: Callable[[str], None] = lambda line: None) -> int:
    """Run a command in a terminal of its own, shown on this one, and speak its voice messages. Its exit code."""
    return (_windows if sys.platform == "win32" else _unix)(command, env, voice_env(voice, env), log)


USAGE = """\
usage: samvada term [--voice samvada|system] [--log FILE] <command> [<argument>...]
       e.g. samvada term ssh myserver      then, on the server: samvada output relay"""


def main(args: list[str]) -> int:
    voice, log = "samvada", None
    args = list(args)
    while args and args[0].startswith("-"):
        if args[0] == "--":
            args = args[1:]
            break
        if args[0] not in ("--voice", "--log") or len(args) < 2 or (args[0] == "--voice" and args[1] not in VOICES):
            say(USAGE)
            return 2
        if args[0] == "--voice":
            voice = args[1]
        else:
            log = Path(args[1])
        args = args[2:]
    if not args:
        say(USAGE)
        return 2
    if voice == "system":
        from . import system
        if system.program(os.environ) is None:
            say(f"term: no system voice here: {system.missing()}")
            return 2
    if log is None:
        return run(args, voice=voice)
    with open(log, "a", encoding="utf-8") as f:
        return run(args, voice=voice, log=lambda line: print(time.strftime("%H:%M:%S"), line, file=f, flush=True))
