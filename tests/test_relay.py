"""The voice message (relay.py): sent to a made-up terminal, taken as a terminal would hand it over. No sound."""

from __future__ import annotations

import base64
import json
import os
import re
import select
import subprocess
import sys
import time

import pytest

from conftest import ROOT

pty = pytest.importorskip("pty")

MSG = re.compile(rb"\x1b\]729;([^;\x1b\x07]*)(?:;([^\x1b\x07]*))?(?:\x1b\\|\x07)")


def at_a_terminal(env, *args, answer="ok", limit=15, **extra):
    """Run samvada with a terminal of its own that answers `answer` (None: a terminal that knows nothing).
    (exit code, what it printed, [(marks, text of the piece)])."""
    vars_ = {**env.vars, "PYTHONPATH": str(ROOT / "src"), **extra}
    pid, fd = pty.fork()
    if pid == 0:
        os.execve(sys.executable, [sys.executable, "-m", "samvada", *args], vars_)
    out, seen, end = b"", 0, time.time() + limit
    while time.time() < end:
        if not select.select([fd], [], [], 0.2)[0]:
            continue
        try:
            data = os.read(fd, 65536)
        except OSError:
            break
        if not data:
            break
        out += data
        for m in MSG.finditer(out, seen):
            seen = m.end()
            marks = dict(x.split("=") for x in m[1].decode().split(":"))
            if answer and marks.get("r") == "1" and "m" not in marks:
                os.write(fd, f"\x1b]729;a=r:i={marks['i']}:s={answer}\x1b\\".encode())
    os.close(fd)
    code = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
    got = [(dict(x.split("=") for x in m[1].decode().split(":")), base64.b64decode(m[2] or b"")) for m in MSG.finditer(out)]
    return code, MSG.sub(b"", out).decode("utf-8", "replace"), got


def test_inline_is_the_default_and_each_level_can_choose(env):
    assert env.run("output").stdout == "output: inline (default)\n"
    assert env.run("output", "relay").stdout == "output: relay (global)\n"
    assert "output: relay (global)" in env.run("status").stdout
    assert env.run("status").stdout.startswith("on relay: the terminal you sit at speaks (global)")
    assert env.run("--session", "output", "inline").stdout == "output: inline (session)\n"
    assert env.run("output", SAMVADA_OUTPUT="relay").stdout == "output: relay (env)\n"
    assert env.run("output", "auto").returncode == 2
    env.run("speak", "en", "hello")
    assert env.played() == ["en"]  # this session speaks here


def test_relay_sends_and_plays_nothing_here(env):
    env.run("output", "relay")
    long = "你好，世界。" * 60
    code, out, got = at_a_terminal(env, "speak", "en", "a\x1b[31m\nb", "zh", long, FAKE_LOCKED="1")
    assert code == 0 and "relayed en zh" in out and "not confirmed" not in out, out
    assert [m["l"] for m, _ in got] == ["en", "zh", "zh", "zh"] and got[0][1] == b"a [31m b"
    assert b"".join(t for _, t in got[1:]).decode() == long
    assert [m.get("m") for m, _ in got] == [None, "1", "1", None] and all(m["r"] == "1" for m, _ in got)
    assert env.lines() == []


def test_every_piece_is_short_enough_for_gnu_screen():
    from samvada import relay
    for env in ({}, {"TMUX": "x"}, {"STY": "x"}):
        got = [relay.wrap(p, env) for p in relay.pieces("zh-Hant", "中" * 680, "a" * 32, True)]
        assert len(got) == 6 and max(map(len, got)) < 640
    assert relay.wrap(relay.osc("a=?:i=x"), {"STY": "x"}) == b"\x1bP\x1b]729;a=?:i=x\x07\x1b\\"
    assert relay.wrap(relay.osc("a=?:i=x"), {"TMUX": "x"}) == b"\x1bPtmux;\x1b\x1b]729;a=?:i=x\x1b\x1b\\\x1b\\"


@pytest.mark.parametrize("answer, code, words, sent", [
    ("off", 1, "not allowed at the other end", 1), ("mute", 0, "muted there", 1), ("full", 1, "too many", 1),
    ("lang", 1, "no voice there", 2), (None, 1, "no answer; nobody spoke", 1)])
def test_it_says_that_nobody_spoke_and_keeps_the_mode(env, answer, code, words, sent):
    got = at_a_terminal(env, "speak", "en", "a", "zh", "b", answer=answer, SAMVADA_OUTPUT="relay")
    assert got[0] == code and words in got[1] and "nobody spoke" in got[1] and len(got[2]) == sent, got
    assert env.lines() == [] and env.run("output").stdout == "output: inline (default)\n"


def test_mute_languages_and_length_count_here_too(env):
    env.run("output", "relay")
    env.run("lang", "--disable-zh")
    code, out, got = at_a_terminal(env, "speak", "zh", "b", "en", "x" * 2049, "fr", "c")
    assert code == 1 and "skipped zh(global)" in out and "longer than 2048 bytes" in out and [m["l"] for m, _ in got] == ["fr"]
    env.run("mute", "TV")
    code, out, got = at_a_terminal(env, "speak", "en", "a")
    assert code == 0 and "silent, muted: TV" in out and not got
    env.run("unmute")
    assert at_a_terminal(env, "speak", "en", "a", SAMVADA="off")[2] == []


def test_an_agents_terminal_is_never_asked(env):
    code, out, got = at_a_terminal(env, "speak", "en", "a", SAMVADA_OUTPUT="relay", CLAUDECODE="1")
    assert code == 0 and "not confirmed" in out and "r" not in got[0][0]


def test_an_agents_shell_uses_its_parents_terminal(env):
    master, slave = pty.openpty()
    name = os.ttyname(slave).removeprefix("/dev/")
    (env.bin / "ps").write_text(f"#!/bin/sh\necho \"{os.getpid()} 1 ?\"\necho \"$PPID {os.getpid()} ?\"\n"
                                f"echo \"1 0 {name}\"\n", encoding="utf-8")
    r = subprocess.run([sys.executable, "-m", "samvada", "speak", "en", "a"], capture_output=True, text=True, encoding="utf-8",
                       env={**env.vars, "PYTHONPATH": str(ROOT / "src"), "SAMVADA_OUTPUT": "relay"}, start_new_session=True,
                       stdin=subprocess.DEVNULL)
    assert r.returncode == 0 and "relayed en, not confirmed" in r.stderr, r
    assert MSG.search(os.read(master, 4096))[2] == b"YQ=="
    os.close(master)
    os.close(slave)


def test_no_terminal_at_all(env):
    r = subprocess.run([sys.executable, "-m", "samvada", "speak", "en", "a"], capture_output=True, text=True, encoding="utf-8",
                       env={**env.vars, "PYTHONPATH": str(ROOT / "src"), "SAMVADA_OUTPUT": "relay"}, start_new_session=True,
                       stdin=subprocess.DEVNULL)
    assert r.returncode == 1 and "no terminal to send it through; nobody spoke" in r.stderr and env.lines() == []


@pytest.mark.parametrize("voice, code, words, sent", [
    (None, 1, "does not pass the voice on yet", 0),
    ({"allowed": False, "ask": None}, 1, "pys voice allow", 0),
    ({"allowed": True, "ask": {"state": "ok", "from": "terminal"}}, 0, "relayed en zh\r\n", 4),
    ({"allowed": True, "ask": {"state": "off", "from": "pys"}}, 1, "no terminal is attached", 1),
    ({"allowed": True, "ask": {"state": "mute", "from": "terminal"}}, 0, "muted there", 1),
    ({"allowed": True, "ask": None}, 1, "no answer", 1)])
def test_through_pys_which_keeps_the_answer(env, voice, code, words, sent):
    """pys (made up) reports the id it was last asked: here the one in the file the test's terminal writes."""
    window = {"wid": 7, **({"voice": voice} if voice else {})}
    (env.tmp / "ls.json").write_text(json.dumps({"windows": [{"wid": 1, "voice": {"allowed": True}}, window]}), encoding="utf-8")
    fake = env.bin / "pys"
    fake.write_text(f"#!{sys.executable}\n"
                    "import json, re, sys\n"
                    f"d = json.load(open({str(env.tmp / 'ls.json')!r}, encoding='utf-8'))\n"
                    "ask = (d['windows'][1].get('voice') or {}).get('ask')\n"
                    f"ids = re.findall(r'a=\\?:i=(\\w+)', open({str(env.tmp / 'screen')!r}, encoding='utf-8').read())\n"
                    "if ask and ids: ask['id'] = ids[-1]\n"
                    "print(json.dumps(d))\n", encoding="utf-8")
    fake.chmod(0o755)
    (env.tmp / "screen").write_text("", encoding="utf-8")
    vars_ = {**env.vars, "PYTHONPATH": str(ROOT / "src"), "SAMVADA_OUTPUT": "relay", "PYS_WINDOW": "7", "CLAUDECODE": "1"}
    pid, fd = pty.fork()
    if pid == 0:
        os.execve(sys.executable, [sys.executable, "-m", "samvada", "speak", "en", "a", "zh", "b"], vars_)
    out = b""
    while True:
        try:
            out += os.read(fd, 65536)
        except OSError:
            break
        (env.tmp / "screen").write_text(out.decode("utf-8", "replace"), encoding="utf-8")
    os.close(fd)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == code, out
    assert words in out.decode("utf-8", "replace") and len(MSG.findall(out)) == sent and b"r=1" not in out, out


def test_in_pys_without_its_command(env):
    code, out, got = at_a_terminal(env, "speak", "en", "a", SAMVADA_OUTPUT="relay", PYS_WINDOW="7")
    assert code == 1 and "pys command is not on PATH; nobody spoke" in out and not got


# -- the other end ---------------------------------------------------------------------------

def heard(env, n, limit=15):
    """The clips played, once `n` were or the time is up."""
    end = time.time() + limit
    while time.time() < end:
        if env.log.exists() and env.log.read_text(encoding="utf-8").count("play ") >= n:
            break
        time.sleep(0.05)
    return env.played()


def test_take_speaks_in_order_and_answers_at_once(env):
    env.run("output", "relay")  # a message taken is spoken here all the same, never sent on
    for lang in ("en", "zh-CN", "fr"):
        r = env.run("take", lang, input="-x; $(touch pwned) `id`")
        assert (r.returncode, r.stdout, r.stderr) == (0, "ok\n", "")
    assert heard(env, 3) == ["en", "zh", "fr"]
    end = time.time() + 5
    while list((env.state / "samvada" / "take").glob("t*")) and time.time() < end:
        time.sleep(0.05)
    assert not list((env.state / "samvada" / "take").glob("t*")) and not os.path.exists("pwned")


def test_take_refuses_with_one_word(env):
    assert env.run("take", "de", input="x").stdout == "lang\n"
    assert env.run("take", "en", input="").stdout == "bad\n"
    assert env.run("take", "en", input="x" * 2049).stdout == "bad\n"
    env.run("lang", "--disable-fr")
    assert env.run("take", "fr", input="x").stdout == "lang\n"
    (env.voices / "tsukuyomi-chan-6lang-fp16.onnx").unlink()
    assert env.run("take", "ja", input="x").stdout == "lang\n"
    assert env.run("take", "en", input="x", FAKE_LOCKED="1").stdout == "mute\n"
    env.run("mute", "TV")
    assert env.run("take", "en", input="x").stdout == "mute\n" and env.run("take", "--ask").stdout == "mute\n"
    env.run("unmute")
    assert env.run("take", "--ask").stdout == "ok\n" and env.run("take", "--ask", "de").stdout == "lang\n"
    d = env.state / "samvada" / "take"
    for i in range(8):
        (d / f"t{i}").write_text("", encoding="utf-8")
    assert env.run("take", "en", input="x").stdout == "full\n"
    old = time.time() - 1000
    for f in d.glob("t*"):
        os.utime(f, (old, old))
    assert env.run("take", "--ask", "en").stdout == "ok\n"  # left behind by killed speakers
    assert env.run("take").returncode == 2 and env.lines() == []
