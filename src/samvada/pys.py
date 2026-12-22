"""The voice's sign in py-screen (pys), a terminal multiplexer: the tab of the window whose
message plays shows a speaker, and a click on it mutes that session; a muted one shows that
and a click unmutes. pys draws and runs `samvada --session mute | unmute` itself; Samvada only
says what is true, with `pys status voice playing | muted | --clear`.

Outside pys, or with a pys that has no `status` yet, nothing happens. The voice never waits
for it and never fails by it."""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Mapping

TIMEOUT = 5  # seconds one `pys status` may take before it is given up


def _start(env: Mapping[str, str], *args: str) -> subprocess.Popen | None:
    if not env.get("PYS_WINDOW"):
        return None
    exe = shutil.which("pys", path=env.get("PATH"))
    if exe is None:
        return None
    try:
        return subprocess.Popen([exe, "status", "voice", *args], env=dict(env),
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
    except OSError:
        return None


def _finish(proc: subprocess.Popen | None) -> None:
    if proc is None:
        return
    try:
        proc.wait(TIMEOUT)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


class Playing:
    """The speaker, on from a message's first clip to its last. It belongs to this process,
    so pys takes it off by itself when the player is killed."""

    def __init__(self, env: Mapping[str, str], key: str | None):
        self.env, self.key, self.proc, self.on = env, key, None, False

    def start(self) -> None:
        if not self.on:
            self.on = True
            self.proc = _start(self.env, "playing", "--owner", str(os.getpid()),
                               *(("--id", self.key) if self.key else ()))

    def stop(self) -> None:
        """Take it off, if it is still ours: a mute meanwhile put its own sign there."""
        if self.on:
            self.on = False
            _finish(self.proc)  # in order: the start must have reached pys first
            if self.proc is not None:
                _finish(_start(self.env, "--clear", "--owner", str(os.getpid())))


def muted(env: Mapping[str, str], key: str | None, on: bool) -> None:
    """This session was muted (or found muted), or unmuted."""
    if on and key:
        _finish(_start(env, "muted", "--id", key, "--agent"))
    elif not on:
        _finish(_start(env, "--clear"))
