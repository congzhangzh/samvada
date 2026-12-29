"""Windows: a command in a pseudo console of its own (ConPTY, Windows 10 1809 and later), and the console we sit in, raw.
The counterpart of pty, tty and termios for term.py; nothing but ctypes."""

from __future__ import annotations

import codecs
import ctypes
import os
import subprocess
import sys
import threading
from collections.abc import Mapping
from ctypes import wintypes as w

if sys.platform != "win32":  # pragma: no cover
    raise ImportError("conpty is for Windows")

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
HPCON = ctypes.c_void_p
STD_INPUT, STD_OUTPUT = w.DWORD(-10), w.DWORD(-11)
INFINITE = 0xFFFFFFFF


class StartupInfo(ctypes.Structure):
    _fields_ = [("cb", w.DWORD), ("reserved", w.LPWSTR), ("desktop", w.LPWSTR), ("title", w.LPWSTR), ("x", w.DWORD),
                ("y", w.DWORD), ("xsize", w.DWORD), ("ysize", w.DWORD), ("xchars", w.DWORD), ("ychars", w.DWORD),
                ("fill", w.DWORD), ("flags", w.DWORD), ("show", w.WORD), ("reserved2n", w.WORD), ("reserved2", ctypes.c_void_p),
                ("stdin", w.HANDLE), ("stdout", w.HANDLE), ("stderr", w.HANDLE), ("attributes", ctypes.c_void_p)]


class ProcessInfo(ctypes.Structure):
    _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE), ("pid", w.DWORD), ("tid", w.DWORD)]


class ScreenInfo(ctypes.Structure):
    _fields_ = [("size", w._COORD), ("cursor", w._COORD), ("attributes", w.WORD), ("window", w.SMALL_RECT), ("maximum", w._COORD)]


def _sig(name: str, result, *args):
    f = getattr(k32, name)
    f.restype, f.argtypes = result, args
    return f


P = ctypes.POINTER
CreatePipe = _sig("CreatePipe", w.BOOL, P(w.HANDLE), P(w.HANDLE), ctypes.c_void_p, w.DWORD)
CloseHandle = _sig("CloseHandle", w.BOOL, w.HANDLE)
ReadFile = _sig("ReadFile", w.BOOL, w.HANDLE, ctypes.c_void_p, w.DWORD, P(w.DWORD), ctypes.c_void_p)
WriteFile = _sig("WriteFile", w.BOOL, w.HANDLE, ctypes.c_char_p, w.DWORD, P(w.DWORD), ctypes.c_void_p)
CreatePseudoConsole = _sig("CreatePseudoConsole", ctypes.c_long, w._COORD, w.HANDLE, w.HANDLE, w.DWORD, P(HPCON))
ResizePseudoConsole = _sig("ResizePseudoConsole", ctypes.c_long, HPCON, w._COORD)
ClosePseudoConsole = _sig("ClosePseudoConsole", None, HPCON)
InitializeProcThreadAttributeList = _sig("InitializeProcThreadAttributeList", w.BOOL, ctypes.c_void_p, w.DWORD, w.DWORD,
                                         P(ctypes.c_size_t))
UpdateProcThreadAttribute = _sig("UpdateProcThreadAttribute", w.BOOL, ctypes.c_void_p, w.DWORD, ctypes.c_size_t, ctypes.c_void_p,
                                 ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p)
CreateProcess = _sig("CreateProcessW", w.BOOL, w.LPCWSTR, w.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, w.BOOL, w.DWORD,
                     ctypes.c_void_p, w.LPCWSTR, P(StartupInfo), P(ProcessInfo))
WaitForSingleObject = _sig("WaitForSingleObject", w.DWORD, w.HANDLE, w.DWORD)
GetExitCodeProcess = _sig("GetExitCodeProcess", w.BOOL, w.HANDLE, P(w.DWORD))
GetStdHandle = _sig("GetStdHandle", w.HANDLE, w.DWORD)
GetConsoleMode = _sig("GetConsoleMode", w.BOOL, w.HANDLE, P(w.DWORD))
SetConsoleMode = _sig("SetConsoleMode", w.BOOL, w.HANDLE, w.DWORD)
ReadConsole = _sig("ReadConsoleW", w.BOOL, w.HANDLE, ctypes.c_void_p, w.DWORD, P(w.DWORD), ctypes.c_void_p)
WriteConsole = _sig("WriteConsoleW", w.BOOL, w.HANDLE, w.LPCWSTR, w.DWORD, P(w.DWORD), ctypes.c_void_p)
GetConsoleScreenBufferInfo = _sig("GetConsoleScreenBufferInfo", w.BOOL, w.HANDLE, P(ScreenInfo))


def _error() -> OSError:
    return ctypes.WinError(ctypes.get_last_error())


class Command:
    """A command in its own pseudo console: `read` what it shows (b"" at its end), `write` what is typed."""

    def __init__(self, command: list[str], env: Mapping[str, str], cols: int, rows: int):
        def pipe() -> tuple[w.HANDLE, w.HANDLE]:
            r, wr = w.HANDLE(), w.HANDLE()
            if not CreatePipe(ctypes.byref(r), ctypes.byref(wr), None, 0):
                raise _error()
            return r, wr

        in_read, self.input = pipe()
        self.output, out_write = pipe()
        self.console, self._lock = HPCON(), threading.Lock()
        failed = CreatePseudoConsole(w._COORD(cols, rows), in_read, out_write, 0, ctypes.byref(self.console))
        CloseHandle(in_read)
        CloseHandle(out_write)
        if failed:
            raise OSError(f"no pseudo console here ({failed & 0xFFFFFFFF:#x}): it needs Windows 10 1809 or later")
        need = ctypes.c_size_t()
        InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(need))
        self._attributes = ctypes.create_string_buffer(need.value)
        info = StartupInfo(cb=ctypes.sizeof(StartupInfo), attributes=ctypes.addressof(self._attributes),
                           flags=0x100)  # STARTF_USESTDHANDLES, all empty: never our own redirected ones
        if not InitializeProcThreadAttributeList(self._attributes, 1, 0, ctypes.byref(need)) or not UpdateProcThreadAttribute(
                self._attributes, 0, 0x20016, self.console, ctypes.sizeof(HPCON), None, None):  # ..._PSEUDOCONSOLE
            raise _error()
        block = ctypes.create_unicode_buffer("".join(f"{k}={v}\0" for k, v in sorted(env.items(), key=lambda kv: kv[0].upper())) + "\0")
        self.process = ProcessInfo()
        line = ctypes.create_unicode_buffer(subprocess.list2cmdline(command))
        # EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT
        if not CreateProcess(None, line, None, None, False, 0x80000 | 0x400, block, None, ctypes.byref(info), ctypes.byref(self.process)):
            e = _error()
            ClosePseudoConsole(self.console)
            raise e

    def read(self) -> bytes:
        buf, n = ctypes.create_string_buffer(65536), w.DWORD()
        return buf.raw[:n.value] if ReadFile(self.output, buf, 65536, ctypes.byref(n), None) else b""

    def write(self, data: bytes) -> None:
        while data:
            n = w.DWORD()
            if not WriteFile(self.input, data, len(data), ctypes.byref(n), None):
                raise _error()
            data = data[n.value:]

    def resize(self, cols: int, rows: int) -> None:
        with self._lock:
            if self.console:
                ResizePseudoConsole(self.console, w._COORD(cols, rows))

    def wait(self) -> int:
        """The exit code, once it ended; its last output is then given out and `read` comes to its end."""
        code = w.DWORD()
        WaitForSingleObject(self.process.process, INFINITE)
        GetExitCodeProcess(self.process.process, ctypes.byref(code))
        with self._lock:
            ClosePseudoConsole(self.console)
            self.console = None
        return ctypes.c_int(code.value).value


class Screen:
    """The console we sit in: raw while in use, then as it was. A redirected side is used as a plain file."""

    def __init__(self) -> None:
        self.stdin, self.stdout = GetStdHandle(STD_INPUT), GetStdHandle(STD_OUTPUT)
        self.old = [self._mode(self.stdin), self._mode(self.stdout)]
        self._decode = codecs.getincrementaldecoder("utf-8")("replace").decode

    @staticmethod
    def _mode(handle) -> int | None:
        mode = w.DWORD()
        return mode.value if GetConsoleMode(handle, ctypes.byref(mode)) else None

    def __enter__(self) -> "Screen":
        if self.old[0] is not None:
            SetConsoleMode(self.stdin, 0x200)  # ENABLE_VIRTUAL_TERMINAL_INPUT, and no line, echo or Ctrl+C handling
        if self.old[1] is not None:
            SetConsoleMode(self.stdout, 0x1 | 0x4 | 0x8)  # processed, VT sequences, no return added to a line feed
        return self

    def __exit__(self, *_) -> None:
        for handle, mode in zip((self.stdin, self.stdout), self.old):
            if mode is not None:
                SetConsoleMode(handle, mode)

    def size(self) -> tuple[int, int] | None:
        info = ScreenInfo()
        if not GetConsoleScreenBufferInfo(self.stdout, ctypes.byref(info)):
            return None
        return info.window.Right - info.window.Left + 1, info.window.Bottom - info.window.Top + 1

    def read(self) -> bytes:
        if self.old[0] is None:
            return os.read(0, 65536)
        text, n = "", w.DWORD()
        buf = ctypes.create_unicode_buffer(4097)
        while not text or "\ud800" <= text[-1] <= "\udbff":  # half of a character beyond U+FFFF: the rest comes next
            if not ReadConsole(self.stdin, buf, 4096, ctypes.byref(n), None):
                return b""
            text += ctypes.wstring_at(buf, n.value)
        return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace").encode("utf-8")

    def write(self, data: bytes) -> None:
        if self.old[1] is None:
            while data:
                data = data[os.write(1, data):]
            return
        text = self._decode(data)  # a character cut by a read waits for its rest
        for i in range(0, len(text), 8000):
            WriteConsole(self.stdout, text[i:i + 8000], len(text[i:i + 8000].encode("utf-16-le")) // 2, None, None)
