"""The picker's full screen (prompt_toolkit), driven through a pipe: keys, mouse, notes."""

from __future__ import annotations

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from samvada import engines, pick

DOWN, ESC = "\x1b[B", "\x1b"


class Output(DummyOutput):
    def __init__(self, rows, columns): self.size = Size(rows=rows, columns=columns)
    def get_size(self): return self.size


class FakeSound:
    status = ""
    def __init__(self): self.played, self.stopped = [], 0
    def play(self, voice, c): self.played.append(c.model)
    def stop(self): self.stopped += 1
    def close(self): pass


def click(x, y, button=0) -> str:
    """xterm's SGR mouse report: pressed, then released (the wheel has no release)."""
    down = f"\x1b[<{button};{x + 1};{y + 1}M"
    return down if button >= 64 else down + f"\x1b[<{button};{x + 1};{y + 1}m"


@pytest.fixture
def picker(env, monkeypatch):
    """Run the real screen on these inputs, one a drawn frame; (code, frames, voices, sound)."""
    for k, v in env.vars.items():
        monkeypatch.setenv(k, v)
    for n in ("amy", "kristin"):
        (env.voices / f"en_US-{n}-medium.onnx").write_text("m", encoding="utf-8")
        (env.voices / f"en_US-{n}-medium.onnx.json").write_text("{}", encoding="utf-8")

    def go(*inputs, size=(30, 100), more=0):
        voices = engines.load_voices(env=env.vars)
        lists = {l: pick.candidates(l, voices[l], [env.voices]) for l in ("en", "zh")}
        lists["en"] += [pick.Candidate(f"v{i}", env.voices / f"v{i}.onnx") for i in range(more)]
        sound, frames, todo = FakeSound(), [], [*inputs, "q"]
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=Output(*size)):
            app = pick._screen(voices, ["en", "zh"], lists, env.vars, sound)

            def look(app):
                if app.renderer.last_rendered_screen is None:  # quitting: the screen is put back
                    return
                data = app.renderer.last_rendered_screen.data_buffer
                frames.append(["".join(data[y][x].char for x in range(size[1])).rstrip()
                               for y in range(size[0])])
                if todo:
                    pipe.send_text(todo.pop(0))
            app.after_render += look
            code = app.run()
        return code, frames, voices, sound
    return go


def at(frame, text) -> tuple[int, int]:
    y = next(y for y, l in enumerate(frame) if text in l)
    return frame[y].index(text), y


def test_it_draws_and_q_quits(picker):
    code, frames, _, _ = picker()
    assert code == 0
    assert frames[0][0].startswith("samvada voices pick · profile") and "[en]" in frames[0][0]
    assert any("en_US-amy-medium" in l for l in frames[0])
    assert "[ ▶ listen ]" in frames[0][-2] and "space listen" in frames[0][-1]


def test_escape_quits_too(picker):
    assert picker(ESC)[0] == 0


def test_keys_listen_stop_and_use(picker):
    code, frames, voices, sound = picker(DOWN, " ", "s", "\r")
    assert sound.played == [voices["en"].model] and sound.stopped == 1
    assert any("en now uses" in l for l in frames[-1])


def test_arrows_change_the_language(picker):
    assert "[zh]" in picker("\x1b[C")[1][-1][0]


def test_the_mouse(picker):
    first = picker()[1][0]
    row, tab, quit_ = at(first, "en_US-amy"), at(first, "zh"), at(first, "[ ✕ quit ]")
    assert "amy" in picker(click(*row))[3].played[0]                 # a click listens
    _, frames, voices, _ = picker(click(*row) + click(*row))         # a double click uses
    assert "amy" in voices["en"].model and any("en now uses" in l for l in frames[-1])
    assert "[zh]" in picker(click(*tab))[1][-1][0]
    assert picker(click(*quit_), "", "")[0] == 0


def test_a_long_list_scrolls_with_the_keys_and_the_wheel(picker):
    _, frames, _, _ = picker(*[click(5, 5, 65)] * 12, more=60)
    assert frames[1][1].endswith(" 4/63")                             # a turn of the wheel: 3 rows
    assert frames[-1][1].endswith(" 37/63") and any("v3" in l for l in frames[-1])
    assert "[ ▶ listen ]" in frames[-1][-2]                           # the buttons stay


def test_a_note_is_typed_with_any_letters(picker, env):
    _, frames, _, sound = picker("n", "warm声q", "\x7f", "Ă", "\r")  # q is a letter here
    assert any("note saved" in l for l in frames[-1]) and not sound.played
    assert list(pick.owner_notes(env.vars).values()) == ["warm声Ă"]


def test_escape_leaves_a_note_unsaved(picker, env):
    assert picker("n", "warm", ESC)[0] == 0 and not pick.owner_notes(env.vars)


def test_a_small_terminal_says_so_and_q_quits(picker):
    code, frames, _, _ = picker(size=(5, 40))
    assert code == 0 and any("too small" in l for l in frames[0])


def test_no_screen_says_why(monkeypatch):
    monkeypatch.setenv("TERM", "dumb")
    assert "dumb" in pick._no_screen()
