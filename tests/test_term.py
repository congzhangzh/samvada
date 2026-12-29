"""`samvada term` (term.py) and the system's own voice (system.py): made-up programs, no sound."""

from __future__ import annotations

import os
import random
import re
import select
import signal
import sys
import time

import pytest

from conftest import ROOT
from samvada import engines, relay, system, term

unix = pytest.mark.skipif(sys.platform == "win32", reason="no pty on Windows")
SV = f"{sys.executable} -m samvada"
ESPEAK = r"""#!/bin/sh
# espeak-ng -v VOICE -w OUT --stdin
echo "espeak-ng $2 $(cat)" >> "$FAKE_LOG"
printf 'RIFF' > "$4"
"""


def test_the_filter_wherever_the_reads_cut():
    msg = b"".join(relay.pieces("zh", "服务器向你问好。" * 40, "a1", True))
    stream = b"\x1b[1mA\x1b" + b"[0m" + msg + b"B\x1b]0;title\x07C\x1b[3" + msg + b"8;5;1mD\x1b]72"
    want = stream.replace(msg, b"")
    for seed in range(1500):
        rnd, f, shown, got, i = random.Random(seed), term.Filter(), b"", [], 0
        while i < len(stream):
            n = rnd.choice((1, 2, 7, 50, 900))
            s, p = f.feed(stream[i:i + n])
            shown, got, i = shown + s, got + p, i + n
        assert shown + f.flush() == want and len(got) == 6 and None not in got, seed


@pytest.mark.parametrize("size", [640, 5000])
def test_a_piece_that_is_too_long_is_dropped_never_shown(size):
    f, shown, got = term.Filter(), b"", []
    data = b"A\x1b]729;l=en;" + b"Q" * size + b"\x1b\\B"
    for i in range(0, len(data), 100):
        s, p = f.feed(data[i:i + 100])
        shown, got = shown + s, got + p
    assert shown == b"AB" and got == [None]


def answers(monkeypatch, pieces, word="ok"):
    """What a Listener answers, and what it hands on to be spoken."""
    out, spoken = [], []
    monkeypatch.setattr(term.Listener, "_word", lambda self, lang, text: spoken.append((lang, text)) or word)
    listener = term.Listener(out.append, {})
    for p in pieces:
        listener.take(p)
    listener.close()
    assert not listener.thread.is_alive()
    return b"".join(out), spoken


def test_the_listener_answers_only_when_asked_and_never_with_the_text(monkeypatch):
    flt = term.Filter()
    pieces = flt.feed(b"".join(relay.pieces("zh", "你好" * 300, "long", True)) + relay.osc("l=en:i=x", "SGk=")
                      + relay.osc("a=?:i=q:l=ja") + relay.osc("a=r:i=z:s=ok"))[1]
    out, spoken = answers(monkeypatch, pieces)
    assert spoken == [("zh", ("你好" * 300).encode()), ("en", b"Hi"), ("ja", None)]
    assert out == relay.osc("a=r:i=long:s=ok") + relay.osc("a=r:i=q:s=ok")


def test_the_listener_refuses_what_is_malformed(monkeypatch):
    bad = [None, b"l=en:i=a b:r=1;SGk=", b"i=a:r=1;SGk=", b"l=en;rm -rf:i=b:r=1;SGk=", b"l=en:i=c:r=1;%%%",
           b"l=../x:i=d:r=1;SGk="] + [b"l=en:i=big:r=1:m=1;" + b"QUJD" * 128] * 6
    out, spoken = answers(monkeypatch, bad)
    assert spoken == [] and re.findall(rb"i=(\w+):s=(\w+)", out) == [(b"a", b"bad"), (b"c", b"bad"), (b"big", b"bad")]


@unix
def in_term(env, *args, keys=b"", limit=20, **extra):
    """Run `samvada term ...` at a terminal: (exit code, everything that reached the screen)."""
    import pty
    vars_ = {**env.vars, "PYTHONPATH": str(ROOT / "src"), **extra}
    pid, fd = pty.fork()
    if pid == 0:
        os.execve(sys.executable, [sys.executable, "-m", "samvada", "term", *args], vars_)
    out, end = b"", time.time() + limit
    while time.time() < end:
        if select.select([fd], [], [], 0.2)[0]:
            try:
                data = os.read(fd, 65536)
            except OSError:
                break
            if not data:
                break
            out += data
            if keys and b"ready" in out:
                os.write(fd, keys)
                keys = b""
    os.close(fd)
    return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), out.decode("utf-8", "replace")


def heard(env, n, what="play ", limit=15):
    end = time.time() + limit
    while time.time() < end:
        if env.log.exists() and env.log.read_text(encoding="utf-8").count(what) >= n:
            break
        time.sleep(0.05)
    time.sleep(0.1)
    return env.lines()


@unix
def test_both_ends_together(env):
    """The other computer's Samvada in relay mode, inside `samvada term` here."""
    code, out = in_term(env, "--log", str(env.tmp / "term.log"), "sh", "-c",
                        f"SAMVADA_OUTPUT=relay {SV} speak en 'Hello there' zh '你好'; exit 7")
    assert code == 7 and "relayed en zh" in out and "729" not in out, out
    assert [l for l in heard(env, 2) if l.startswith("play ")] == ["play 1-en.wav", "play 1-zh.wav"]
    log = (env.tmp / "term.log").read_text(encoding="utf-8")
    assert log.count(" ok: message ") == 2 and "Hello" not in log


@unix
def test_a_message_right_before_the_end_is_spoken(env):
    code, _ = in_term(env, "printf", relay.osc("l=en:i=last", "SGk=").decode().replace("\x1b", "\\033").replace("\\\\", "\\"))
    assert code == 0 and "play 1-en.wav" in heard(env, 1)


@unix
def test_mute_here_is_said_there(env):
    env.run("mute", "TV")
    code, out = in_term(env, "sh", "-c", f"SAMVADA_OUTPUT=relay XDG_STATE_HOME={env.tmp}/there {SV} speak en hi")
    assert code == 0 and "muted there" in out and "nobody spoke" in out and env.lines() == []


@unix
def test_keys_go_in_and_the_terminal_comes_back(env):
    code, out = in_term(env, "sh", "-c", "echo ready; read x; echo \"got <$x>\"; printf 'end\\033'", keys="né\r".encode())
    assert code == 0 and "got <né>" in out and out.endswith("end\x1b")
    code, out = in_term(env, "no-such-program")
    assert code == 127 and "no-such-program: No such file" in out


@unix
def test_a_kill_gives_the_terminal_back(env):
    import pty
    import termios
    vars_ = {**env.vars, "PYTHONPATH": str(ROOT / "src")}
    master, slave = pty.openpty()
    before = termios.tcgetattr(slave)
    import subprocess
    p = subprocess.Popen([sys.executable, "-m", "samvada", "term", "sleep", "30"], stdin=slave, stdout=slave, stderr=slave, env=vars_)
    end = time.time() + 10
    while termios.tcgetattr(slave) == before and time.time() < end:
        time.sleep(0.02)
    assert termios.tcgetattr(slave) != before
    p.send_signal(signal.SIGTERM)
    assert p.wait(10) == 128 + signal.SIGTERM and termios.tcgetattr(slave) == before
    os.close(slave)
    os.close(master)


def test_usage(env):
    for args in ((), ("--voice", "x", "sh"), ("--voice",), ("--nonsense", "sh")):
        assert env.run("term", *args).returncode == 2


# -- the system's own voice -------------------------------------------------------------------

@pytest.mark.skipif(sys.platform != "linux", reason="espeak-ng is Linux's")
def test_the_system_voice_here_and_in_term(env):
    r = env.run("term", "--voice", "system", "true")
    assert r.returncode == 2 and "install espeak-ng" in r.stderr
    r = env.run("speak", "en", "hi", SAMVADA_PROFILE="system")  # chosen and missing: no other voice steps in
    assert r.returncode == 1 and "no system voice here: install espeak-ng" in r.stderr and env.lines() == []
    assert env.run("take", "en", input="hi", SAMVADA_PROFILE="system").stdout == "lang\n"
    assert "install espeak-ng" in env.run("doctor", SAMVADA_PROFILE="system").stdout
    p = env.bin / "espeak-ng"
    p.write_text(ESPEAK, encoding="utf-8")
    p.chmod(0o755)
    r = env.run("speak", "en", "hi [[volm 0]]", "zh", "你好", SAMVADA_PROFILE="system")
    assert r.returncode == 0, r.stderr
    lines = env.lines()
    assert [l for l in lines if l.startswith("espeak")] == ["espeak-ng en-us hi [ [volm 0] ]", "espeak-ng cmn 你好"]
    assert "system" in env.run("profile", "list").stdout and "[ok" not in env.run("doctor", SAMVADA_PROFILE="system").stderr
    code, out = in_term(env, "--voice", "system", "sh", "-c", f"SAMVADA_OUTPUT=relay {SV} speak fr bonjour")
    assert code == 0 and "relayed fr" in out
    assert "espeak-ng fr bonjour" in heard(env, 1)


def test_the_mac_voices(monkeypatch, tmp_path):
    listed = ("Albert              en_US    # Hello! My name is Albert.\n"
              "Eddy (中文（中国大陆）)     zh_CN    # 你好！我叫Eddy。\n"
              "Kyoko               ja_JP    # こんにちは!\nSamantha            en_US    # Hello!\n"
              "Tingting            zh_CN    # 你好！我叫婷婷。\n")
    assert [system.mac_voice(l, listed) for l in ("en", "zh", "ja", "fr")] == ["Samantha", "Tingting", "Kyoko", None]
    assert system.mac_voice("zh", listed.replace("Tingting ", "Other    ")) == "Eddy (中文（中国大陆）)"
    monkeypatch.setattr(sys, "platform", "darwin")
    cmd = system.command("/usr/bin/say", "en", "Eddy (x)", tmp_path / "a.wav")
    assert cmd[1:3] == ["-v", "Eddy (x)"] and cmd[-2:] == ["-f", "-"]


def test_the_system_profile_stands_alone(monkeypatch):
    voices = engines.load_voices(env=term.voice_env("system", {"HOME": "/nowhere"}))
    assert {v.engine for v in voices.values()} == {"system"} and not any(v.fallback for v in voices.values())
    with pytest.raises(ValueError):
        term.voice_env("auto", {})
