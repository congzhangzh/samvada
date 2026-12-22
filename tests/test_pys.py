"""The voice's sign in pys: on while a message plays, off after it, muted and unmuted; and a
mute stops the message that is playing. A fake pys writes down what it was asked."""

from __future__ import annotations

import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
IN_PYS = {"PYS_WINDOW": "7"}


@pytest.fixture
def asked(env):
    """The fake pys; what it was asked, with this machine's pids as N."""
    p = env.bin / "pys"
    p.write_text(f'#!/bin/sh\necho "$@" >> "{env.tmp}/pys.log"\n', encoding="utf-8")
    p.chmod(0o755)
    f = env.tmp / "pys.log"

    def read() -> list[str]:
        text = f.read_text(encoding="utf-8") if f.exists() else ""
        return re.sub(r"--owner \d+", "--owner N", text).splitlines()
    return read


ON = "status voice playing --owner N --id test-session"
OFF = "status voice --clear --owner N"
MUTED = "status voice muted --id test-session --agent"


def test_the_sign_is_on_while_it_speaks(env, asked):
    r = env.run("speak", "en", "a", "fr", "b", **IN_PYS)
    assert r.returncode == 0, r.stderr
    assert env.played() == ["en", "fr"]
    assert asked() == [ON, OFF]                    # once for the message, not per clip


def test_mute_and_unmute_of_a_session(env, asked):
    assert env.run("--session", "mute", "x", **IN_PYS).returncode == 0
    assert env.run("speak", "en", "a", **IN_PYS).returncode == 0      # silent: said again
    assert env.run("--session", "unmute", **IN_PYS).returncode == 0
    assert asked() == [MUTED, MUTED, "status voice --clear"]
    assert env.run("mute", "x", **IN_PYS).returncode == 0             # everywhere: no tab's
    assert len(asked()) == 3


def test_outside_pys_or_with_a_pys_that_fails(env, asked):
    assert env.run("speak", "en", "a").returncode == 0
    assert asked() == []
    (env.bin / "pys").write_text("#!/bin/sh\nexit 2\n", encoding="utf-8")   # an older pys
    r = env.run("speak", "en", "a", **IN_PYS)
    assert r.returncode == 0 and r.stderr == ""
    assert env.played() == ["en", "en"]


def test_a_mute_stops_the_sentence(env, asked):
    p = env.bin / "paplay"
    p.write_text('#!/bin/sh\necho "play $(basename "$1")" >> "$FAKE_LOG"\nexec sleep 20\n',
                 encoding="utf-8")
    p.chmod(0o755)
    e = {**env.vars, **IN_PYS, "PYTHONPATH": str(ROOT / "src")}
    t0 = time.time()
    proc = subprocess.Popen([sys.executable, "-m", "samvada", "speak", "en", "a", "fr", "b"], env=e)
    while not env.log.exists() or "play " not in env.log.read_text(encoding="utf-8"):
        assert time.time() - t0 < 15
        time.sleep(0.05)
    assert env.run("--session", "mute", "x", **IN_PYS).returncode == 0
    assert proc.wait(10) == 0
    assert env.played() == ["en"]                  # the second clip was never started
    assert asked() == [ON, MUTED, OFF]             # OFF names the player: pys keeps MUTED
