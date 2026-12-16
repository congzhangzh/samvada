"""samvada/screen.py: the picker's full screen on Windows, here on a fake console."""

from __future__ import annotations

import re
import sys

import pytest

from samvada import engines, pick, screen


class FakeConsole:
    def __init__(self, keys, size=(24, 100)):
        self.keys, self._size, self.out, self.closed = list(keys), size, [], False

    def open(self): pass
    def close(self): self.closed = True
    def size(self): return self._size
    def write(self, text): self.out.append(text)
    def read(self, ms): return self.keys.pop(0) if self.keys else (None if ms >= 0 else 13)

    def shown(self) -> list[str]:
        """The rows as last drawn, without the escape sequences."""
        rows = {}
        for y, text in re.findall(r"\x1b\[(\d+);1H\x1b\[0m\x1b\[2K(.*?)(?=\x1b\[\d+;1H\x1b\[0m|$)", "".join(self.out), re.S):
            rows[int(y)] = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text)
        return [rows.get(y, "") for y in range(1, self._size[0] + 1)]


def amy(env) -> None:
    (env.voices / "en_US-amy-medium.onnx").write_text("m", encoding="utf-8")
    (env.voices / "en_US-amy-medium.onnx.json").write_text("{}", encoding="utf-8")


def picker(monkeypatch, env, keys, **kw):
    """The real picker on the fake console; returns (exit code, console, the voices after it)."""
    for k, v in env.vars.items():
        monkeypatch.setenv(k, v)
    console = FakeConsole(keys, **kw)
    monkeypatch.setattr(pick, "_curses", lambda: screen)
    monkeypatch.setattr(screen, "Console", lambda: console)
    amy(env)
    voices = engines.load_voices(env=env.vars)
    lists = {l: pick.candidates(l, voices[l], [env.voices]) for l in ("en", "zh")}
    return pick._tui(voices, ["en", "zh"], lists, env.vars), console, voices


def test_the_picker_draws_and_q_quits(env, monkeypatch):
    code, console, _ = picker(monkeypatch, env, [None, ord("q")])
    assert code == 0 and console.closed
    rows = console.shown()
    assert "samvada voices pick" in rows[0] and "[en]" in rows[0]
    assert any("en_US-lessac-high" in r for r in rows) and "[ ▶ listen ]" in rows[22]
    assert "space listen" in rows[23]


def test_keys_move_and_enter_uses(env, monkeypatch):
    voices = engines.load_voices(env=env.vars)
    amy(env)
    names = [c.model for c in pick.candidates("en", voices["en"], [env.voices])]
    at = next(i for i, m in enumerate(names) if "amy" in m)
    code, console, after = picker(monkeypatch, env, [screen.KEY_DOWN] * at + [13, None, ord("q")])
    assert code == 0 and "amy" in after["en"].model
    assert any("en now uses" in r for r in console.shown())


def test_the_mouse_clicks_a_tab_and_a_button(env, monkeypatch):
    title = "samvada voices pick · profile kokoro   "
    code, console, _ = picker(monkeypatch, env, [(len(title) + 7, 0, screen.BUTTON1_CLICKED), None, ord("q")])
    assert code == 0 and "[zh]" in console.shown()[0]


def test_a_note_is_typed_with_any_letters(env, monkeypatch):
    note = [ord("n"), *map(ord, "warm声ď"), screen.KEY_BACKSPACE, ord("Ă"), 13, None, ord("q")]
    code, console, _ = picker(monkeypatch, env, note)
    assert code == 0 and any("note saved" in r for r in console.shown())
    assert any("warm声Ă" in n for n in pick.owner_notes(env.vars).values())


def test_too_small_says_so(env, monkeypatch):
    code, console, _ = picker(monkeypatch, env, [None, ord("q")], size=(10, 40))
    assert code == 0 and "too small" in console.shown()[0]


def drawn(size=(3, 10)):
    c = FakeConsole([], size)
    s = screen.Screen(c)
    s.getmaxyx()
    c.out.clear()
    return c, s


def test_wide_text_is_cut_at_the_edge_and_columns_are_said_again():
    c, s = drawn()
    s.addstr(0, 0, "ab中文字体大")           # 2 + 4 wide ones fill the 10 columns
    s.refresh()
    assert c.shown()[0] == "ab中文字体"
    assert "中\x1b[5G文" in c.out[0]        # the column after a character of unsure width
    s.addstr(9, 0, "below the screen")       # cut, not an error
    c.out.clear()
    s.refresh()
    assert not c.out                         # nothing changed: nothing sent


def test_a_resize_draws_everything_again():
    c, s = drawn()
    s.addstr(0, 0, "hi")
    s.refresh()
    c.out.clear()
    c._size = (4, 20)
    assert s.getmaxyx() == (4, 20)
    s.addstr(0, 0, "hi")
    s.refresh()
    assert "\x1b[2J" in c.out[0] and c.shown()[0] == "hi"


def test_windows_events():
    assert screen.key_of(True, 0x28, 0) == screen.KEY_DOWN
    assert screen.key_of(True, 0x51, ord("q")) == ord("q")
    assert screen.key_of(False, 0x51, ord("q")) is None            # its release
    assert screen.key_of(True, 0x10, 0) is None                    # Shift alone
    assert screen.key_of(False, 0x12, 0xE9) == 0xE9                # Alt+0233
    assert screen.mouse_of(3, 4, 1, 0) == (3, 4, screen.BUTTON1_CLICKED)
    assert screen.mouse_of(3, 4, 1, 2) == (3, 4, screen.BUTTON1_DOUBLE_CLICKED)
    assert screen.mouse_of(3, 4, 0, 0) is None and screen.mouse_of(3, 4, 1, 1) is None
    assert screen.mouse_of(0, 0, 0x00780000, 4)[2] == screen.BUTTON4_PRESSED
    assert screen.mouse_of(0, 0, 0xFF880000, 4)[2] == screen.BUTTON5_PRESSED


def test_the_console_is_restored_after_an_error():
    c = FakeConsole([])
    with pytest.raises(ZeroDivisionError):
        screen.wrapper(lambda s: 1 / 0, c)
    assert c.closed


@pytest.mark.skipif(sys.platform == "win32", reason="there it opens")
def test_elsewhere_there_is_no_windows_console():
    with pytest.raises(screen.error):
        screen.Console()
