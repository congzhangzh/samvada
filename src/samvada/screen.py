"""The voice picker's full screen on Windows, whose Python has no curses.

The part of curses that pick.py uses, under the same names, on the Windows console: what is
drawn goes out as VT sequences (Windows 10 and later), keys and the mouse come in through
ReadConsoleInputW. Pure Python (ctypes), so it is the same on x64 and ARM64, from uv, pip or a
standalone bundle, with nothing to install. Linux and macOS use curses itself.

Screen draws and reads through a small console object (`Console`: size, write, read); the tests
give it a fake one.
"""

from __future__ import annotations

import sys
import time
import unicodedata

A_NORMAL, A_BOLD, A_DIM, A_UNDERLINE, A_REVERSE = 0, 1, 2, 4, 8
SGR = ((A_BOLD, "1"), (A_DIM, "2"), (A_UNDERLINE, "4"), (A_REVERSE, "7"))
KEYS_FROM = 0x110000  # past the last character: a key is never mistaken for a letter
(KEY_DOWN, KEY_UP, KEY_LEFT, KEY_RIGHT, KEY_BACKSPACE, KEY_NPAGE, KEY_PPAGE, KEY_ENTER,
 KEY_MOUSE) = range(KEYS_FROM, KEYS_FROM + 9)
BUTTON1_CLICKED, BUTTON1_DOUBLE_CLICKED, BUTTON4_PRESSED, BUTTON5_PRESSED = 4, 8, 0x10000, 0x200000


class error(Exception):  # noqa: N801 (curses.error)
    pass


def cells(ch: str) -> int:
    if unicodedata.combining(ch) or unicodedata.category(ch) in ("Cf", "Mn", "Me"):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in "WF" else 1


class Screen:
    """curses' window, as far as pick.py goes. Drawing fills a grid; refresh sends the rows
    that changed. What does not fit is cut, never an error."""

    def __init__(self, console):
        self.console, self.wait = console, -1
        self.size, self.sent, self.mouse, self.cursor = (0, 0), {}, None, False
        self.erase()

    def getmaxyx(self) -> tuple[int, int]:
        size = self.console.size()
        if size != self.size:  # resized: everything is drawn again
            self.size, self.sent = size, {}
            self.console.write("\x1b[0m\x1b[2J")
            self.erase()
        return size

    def erase(self) -> None:
        h, w = self.size
        self.grid = [[(" ", 0)] * w for _ in range(h)]

    def addnstr(self, y: int, x: int, text: str, n: int, attr: int = 0) -> None:
        h, w = self.size
        if not 0 <= y < h:
            return
        for ch in text[:max(0, n)]:
            if ord(ch) < 32 or ord(ch) == 127:
                ch = " "
            k = cells(ch)
            if x + max(k, 1) > w:
                return
            if k == 0:  # joins the character before it
                if x:
                    c, a = self.grid[y][x - 1]
                    self.grid[y][x - 1] = (c + ch, a)
                continue
            self.grid[y][x] = (ch, attr)
            if k == 2:
                self.grid[y][x + 1] = ("", attr)  # its second half
            x += k

    def addstr(self, y: int, x: int, text: str, attr: int = 0) -> None:
        self.addnstr(y, x, text, len(text), attr)

    @staticmethod
    def _row(y: int, row: list[tuple[str, int]]) -> str:
        out, now, sure = [f"\x1b[{y + 1};1H\x1b[0m\x1b[2K"], 0, True
        end = max((i + 1 for i, c in enumerate(row) if c != (" ", 0)), default=0)
        for x, (ch, attr) in enumerate(row[:end]):
            if not ch:
                continue
            if not sure:  # some consoles draw ● or ▶ two cells wide: say the column again
                out.append(f"\x1b[{x + 1}G")
            if attr != now:
                out.append("\x1b[" + ";".join(["0", *(c for a, c in SGR if attr & a)]) + "m")
                now = attr
            out.append(ch)
            sure = ch.isascii()
        return "".join(out) + "\x1b[0m"

    def refresh(self) -> None:
        out = []
        for y, row in enumerate(self.grid):
            if self.sent.get(y) != row:
                out.append(self._row(y, row))
                self.sent[y] = list(row)
        if out:
            self.console.write("".join(out))

    def timeout(self, ms: int) -> None:
        self.wait = ms

    def getch(self) -> int:
        """A key's number, KEY_MOUSE (then getmouse), or -1 when nothing came in time."""
        k = self.console.read(self.wait)
        if isinstance(k, tuple):
            self.mouse = k
            return KEY_MOUSE
        return -1 if k is None else k

    def getstr(self, y: int, x: int, n: int) -> bytes:
        """One line typed at (y, x), shown as it is typed; Enter ends it."""
        text, room = "", max(1, self.size[1] - x - 1)
        while True:
            shown = text
            while sum(map(cells, shown)) > room:
                shown = shown[1:]
            self.addnstr(y, x, " " * room, room)
            self.addnstr(y, x, shown, len(shown))
            self.refresh()
            self.console.write(f"\x1b[{y + 1};{x + 1 + sum(map(cells, shown))}H")
            k = self.getch()
            if k in (10, 13, KEY_ENTER):
                return text.encode("utf-8", "replace")
            if k in (8, 127, KEY_BACKSPACE):
                text = text[:-1]
            elif 32 <= k < KEYS_FROM:
                text = (text + chr(k))[:n]


_screen: Screen | None = None


def wrapper(main, console=None):
    """Run main(screen) on the full screen; the console is as before afterwards, whatever happens."""
    global _screen
    console = console or Console()
    console.open()
    try:
        _screen = Screen(console)
        _screen.getmaxyx()
        return main(_screen)
    finally:
        _screen = None
        console.close()


def curs_set(visible: int) -> None:
    _screen.console.write("\x1b[?25h" if visible else "\x1b[?25l")


def getmouse() -> tuple[int, int, int, int, int]:
    m, _screen.mouse = _screen.mouse, None
    if m is None:
        raise error("no mouse event")
    x, y, button = m
    return 0, x, y, 0, button


def mousemask(mask: int) -> int:  # every event pick.py asks for comes anyway
    return mask


def mouseinterval(ms: int) -> int:  # Windows itself tells a double click
    return ms


def echo() -> None:  # getstr shows what is typed
    pass


noecho = echo

KEYS = {0x26: KEY_UP, 0x28: KEY_DOWN, 0x25: KEY_LEFT, 0x27: KEY_RIGHT, 0x21: KEY_PPAGE,
        0x22: KEY_NPAGE, 0x08: KEY_BACKSPACE}  # virtual-key codes


def key_of(down: bool, vk: int, char: int) -> int | None:
    """A KEY_EVENT_RECORD as a key number. Alt's release carries a character typed by its code."""
    if not down and not (vk == 0x12 and char):
        return None
    return KEYS.get(vk) or char or None


def mouse_of(x: int, y: int, buttons: int, flags: int) -> tuple[int, int, int] | None:
    """A MOUSE_EVENT_RECORD as (x, y, button), or None for one pick.py has no use for."""
    if flags == 4:  # the wheel: the high word of the buttons is signed, up is positive
        return x, y, BUTTON5_PRESSED if buttons & 0x80000000 else BUTTON4_PRESSED
    if buttons & 1 and flags in (0, 2):  # pressed; 2: the second press of a double click
        return x, y, BUTTON1_DOUBLE_CLICKED if flags == 2 else BUTTON1_CLICKED
    return None


class Console:
    """The Windows console this process is attached to."""

    def __init__(self):
        if sys.platform != "win32":
            raise error("the Windows console only")
        import ctypes
        from ctypes import wintypes as w

        class Key(ctypes.Structure):
            _fields_ = [("down", w.BOOL), ("repeat", w.WORD), ("vk", w.WORD), ("scan", w.WORD),
                        ("char", w.WORD), ("state", w.DWORD)]

        class Mouse(ctypes.Structure):
            _fields_ = [("x", w.SHORT), ("y", w.SHORT), ("buttons", w.DWORD), ("state", w.DWORD),
                        ("flags", w.DWORD)]

        class Event(ctypes.Union):
            _fields_ = [("key", Key), ("mouse", Mouse)]

        class Record(ctypes.Structure):
            _fields_ = [("type", w.WORD), ("event", Event)]

        class Info(ctypes.Structure):
            _fields_ = [("size", w._COORD), ("cursor", w._COORD), ("attributes", w.WORD),
                        ("window", w.SMALL_RECT), ("largest", w._COORD)]

        self.ct, self.w, self.Record, self.Info = ctypes, w, Record, Info
        k = self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateFileW.restype = w.HANDLE
        k.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE]
        k.GetConsoleMode.argtypes = [w.HANDLE, w.LPDWORD]
        k.SetConsoleMode.argtypes = [w.HANDLE, w.DWORD]
        k.GetConsoleScreenBufferInfo.argtypes = [w.HANDLE, ctypes.POINTER(Info)]
        k.WriteConsoleW.argtypes = [w.HANDLE, w.LPCWSTR, w.DWORD, w.LPDWORD, w.LPVOID]
        k.ReadConsoleInputW.argtypes = [w.HANDLE, ctypes.POINTER(Record), w.DWORD, w.LPDWORD]
        k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
        k.CloseHandle.argtypes = [w.HANDLE]
        self.queue: list = []
        self.half = 0  # the first half of a character outside the BMP

    def _handle(self, name: str):
        h = self.k.CreateFileW(name, 0xC0000000, 3, None, 3, 0, None)  # read and write, shared
        if h in (None, self.w.HANDLE(-1).value):
            raise error(f"no console: {self.ct.WinError(self.ct.get_last_error())}")
        return h

    def _mode(self, h) -> int:
        m = self.w.DWORD()
        if not self.k.GetConsoleMode(h, self.ct.byref(m)):
            raise error("not a console")
        return m.value

    def open(self) -> None:
        self.inp, self.out = self._handle("CONIN$"), self._handle("CONOUT$")
        self.modes = self._mode(self.inp), self._mode(self.out)
        # VT output (no Windows before 10 has it), no line break of its own at the last column
        if not self.k.SetConsoleMode(self.out, self.modes[1] | 0x1 | 0x4 | 0x8):
            raise error("this console has no VT sequences")
        # keys as they come, the mouse, resizes; Ctrl-C still interrupts; no QuickEdit (it
        # would take the mouse for itself)
        self.k.SetConsoleMode(self.inp, 0x1 | 0x8 | 0x10 | 0x80)
        self.write("\x1b[?1049h\x1b[2J")

    def close(self) -> None:
        self.write("\x1b[0m\x1b[?25h\x1b[?1049l")
        self.k.SetConsoleMode(self.inp, self.modes[0] | 0x80)
        self.k.SetConsoleMode(self.out, self.modes[1])
        self.k.CloseHandle(self.inp)
        self.k.CloseHandle(self.out)

    def _info(self):
        i = self.Info()
        if not self.k.GetConsoleScreenBufferInfo(self.out, self.ct.byref(i)):
            raise error("not a console")
        return i

    def size(self) -> tuple[int, int]:
        r = self._info().window
        return r.Bottom - r.Top + 1, r.Right - r.Left + 1

    def write(self, text: str) -> None:
        n = self.w.DWORD()
        for i in range(0, len(text), 8000):  # older consoles take at most 64 KB at once
            part = text[i:i + 8000]
            units = len(part.encode("utf-16-le", "surrogatepass")) // 2
            self.k.WriteConsoleW(self.out, part, units, self.ct.byref(n), None)

    def read(self, ms: int):
        """The next key number or mouse (x, y, button); None when `ms` pass without one (-1: wait)."""
        end = None if ms < 0 else time.monotonic() + ms / 1000
        while not self.queue:
            left = 0.1 if end is None else end - time.monotonic()
            if left <= 0:
                return None
            # in short steps: Ctrl-C reaches Python only between two calls
            if self.k.WaitForSingleObject(self.inp, int(min(left, 0.1) * 1000) + 1) != 0:
                continue
            records, n = (self.Record * 32)(), self.w.DWORD()
            if not self.k.ReadConsoleInputW(self.inp, records, 32, self.ct.byref(n)):
                raise error("the console went away")
            for r in records[:n.value]:
                if r.type == 1:
                    e = r.event.key
                    self._key(key_of(bool(e.down), e.vk, e.char), max(1, e.repeat))
                elif r.type == 2:
                    e, top = r.event.mouse, self._info().window
                    m = mouse_of(e.x - top.Left, e.y - top.Top, e.buttons, e.flags)
                    if m:
                        self.queue.append(m)
        return self.queue.pop(0)

    def _key(self, k: int | None, repeat: int) -> None:
        if k is None:
            return
        if 0xD800 <= k < 0xDC00:
            self.half = k
            return
        if 0xDC00 <= k < 0xE000:
            if self.half:
                self.queue.append(0x10000 + ((self.half - 0xD800) << 10) + k - 0xDC00)
            self.half = 0
            return
        self.queue += [k] * repeat
