"""`samvada term` and the system's voice on a real Windows (conpty.py). No fakes there: its own console, its own voice."""

from __future__ import annotations

import base64
import os
import subprocess
import sys
import threading
import wave
from pathlib import Path

import pytest

from samvada import relay, system, term

ROOT = Path(__file__).resolve().parent.parent
windows = pytest.mark.skipif(sys.platform != "win32", reason="Windows")
CHILD = r"""
import os, sys, threading
from samvada import conpty, relay
with conpty.Screen() as s:
    s.write(("size %sx%s 中文 " % s.size()).encode())
    s.write(b"".join(relay.pieces(sys.argv[1], sys.argv[2], "a1", True)))
    s.write(b"ready\r\n")
    got = b""
    def read():
        global got
        while not got.endswith(b"!"):
            got += s.read()
    t = threading.Thread(target=read, daemon=True); t.start(); t.join(15)
    s.write(b"GOT " + got.hex().encode() + b" size %dx%d END\r\n" % s.size())
os._exit(7)
"""


def test_an_answer_as_key_presses():
    assert term.typed("\x1bé😀".encode()) == b"\x1b[0;;00027;1;;1_\x1b[0;;00233;1;;1_\x1b[0;;55357;1;;1_\x1b[0;;56832;1;;1_"
    assert all(len(term.typed(c.encode())) == 16 for c in "a\x1b中")


def test_the_windows_command(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "win32")
    cmd = system.command("powershell.exe", "zh", "default", tmp_path / "it's.wav")
    script = base64.b64decode(cmd[-1]).decode("utf-16-le")
    assert cmd[-2] == "-EncodedCommand" and "it''s.wav'" in script and "-ne 'zh-CN'" in script and "-eq 'zh'" in script
    script = base64.b64decode(system.command("p", "en", "x'; bad ’", tmp_path / "a.wav")[-1]).decode("utf-16-le")
    assert "$name = 'x''; bad ’’'" in script


def vars_(tmp_path, **extra):
    return {**{k: v for k, v in os.environ.items() if not k.startswith("SAMVADA")}, "PYTHONPATH": str(ROOT / "src"), "PYTHONUTF8": "1",
            "XDG_STATE_HOME": str(tmp_path / "state"), "SAMVADA_SESSION": "test", **extra}


def in_console(tmp_path, *args, keys=b"", resize=None, **extra):
    """`samvada term ...` in a console of its own, as in Windows Terminal: (exit code, the screen's bytes)."""
    from samvada import conpty
    c = conpty.Command([sys.executable, "-m", "samvada", "term", *args], vars_(tmp_path, **extra), 100, 30)
    code, out = [], b""
    w = threading.Thread(target=lambda: code.append(c.wait()), daemon=True)
    w.start()
    while data := c.read():
        out += data
        if keys and b"ready" in out:
            if resize:
                c.resize(*resize)
                threading.Event().wait(1.5)
            else:
                threading.Event().wait(3)  # the answer first
            c.write(keys)
            keys = b""
    w.join(5)
    return code[0], out


@windows
@pytest.mark.parametrize("lang,word", [("en", "ok"), ("ja", "lang")])
def test_the_whole_way(tmp_path, lang, word):
    """A message out, its answer back in, typed keys, the size, the exit code; and Windows' own voice gets the text."""
    if lang == "ja" and system.speaks("ja"):
        pytest.skip("this Windows has a Japanese voice")
    child = tmp_path / "child.py"
    child.write_text(CHILD, encoding="utf-8")
    log = tmp_path / "term.log"
    code, out = in_console(tmp_path, "--voice", "system", "--log", str(log), sys.executable, str(child), lang, "Hello there. " * 60,
                           keys="né中!".encode())
    print(out, log.read_text(encoding="utf-8"))
    assert code == 7 and b"729" not in out and "中文".encode() in out
    flat = out.replace(b"\r\n", b"")
    assert (relay.osc(f"a=r:i=a1:s={word}") + "né中!".encode()).hex().encode() in flat
    assert f" {word}: message a1" in log.read_text(encoding="utf-8")


@windows
def test_the_window_changes_its_size(tmp_path):
    child = tmp_path / "child.py"
    child.write_text(CHILD, encoding="utf-8")
    code, out = in_console(tmp_path, sys.executable, str(child), "xx", "hi", keys=b"!", resize=(90, 25))
    print(out)
    assert code == 7 and b"100x30" in out and b"90x25" in out


@windows
def test_no_such_program_and_a_plain_pipe(tmp_path):
    code, out = in_console(tmp_path, "no-such-program")
    assert code == 127 and b"no-such-program" in out
    r = subprocess.run([sys.executable, "-m", "samvada", "term", "cmd", "/c", "echo hi& exit 5"], env=vars_(tmp_path), capture_output=True,
                       stdin=subprocess.DEVNULL, timeout=30)
    assert r.returncode == 5 and b"hi" in r.stdout, r


@windows
def test_the_voice_of_windows(tmp_path):
    env = vars_(tmp_path, SAMVADA_PROFILE="system")
    r = subprocess.run([sys.executable, "-m", "samvada", "speak", "--save", str(tmp_path / "clips"), "en",
                        "Hello from Windows. It's <b>five</b> o'clock — really."], env=env, capture_output=True, encoding="utf-8",
                       errors="replace", timeout=90)
    clips = list((tmp_path / "clips").glob("*.wav"))
    assert r.returncode == 0 and len(clips) == 1, r
    with wave.open(str(clips[0]), "rb") as f:
        assert f.getnframes() / f.getframerate() > 2
    r = subprocess.run([sys.executable, "-m", "samvada", "doctor"], env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=90)
    print(r.stdout, r.stderr)
    assert "Traceback" not in r.stderr
    if not system.speaks("ja"):
        r = subprocess.run([sys.executable, "-m", "samvada", "speak", "ja", "はい"], env=env, capture_output=True, encoding="utf-8",
                           errors="replace", timeout=90)
        assert r.returncode == 1 and "no voice for ja: add a voice" in r.stderr, r
