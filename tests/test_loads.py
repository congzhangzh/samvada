"""`samvada doctor` on Windows: does each engine's ONNX Runtime load, and what to do if not."""

import os
import sys
from pathlib import Path

import pytest

from samvada import doctor, loads, paths
from samvada.state import State, session_key

CMD = [sys.executable, "-s", "-m", "piper"]


@pytest.mark.parametrize("code, state", [
    ("pass", "ok"),
    ("import faulthandler; faulthandler._sigsegv()", "crashed"),
    ("import no_such_module_here", "failed"),
])
def test_check(code, state):
    r = loads.check(CMD, os.environ, code=code)
    assert r.state == state
    if state == "failed":
        assert "no_such_module_here" in r.detail


def test_check_of_a_program_on_path_is_unknown():
    assert loads.check(["/usr/bin/piper"], os.environ).state == "unknown"


def test_advice_states_facts_and_never_says_delete():
    lines = loads.advice(loads.Load("crashed", "exit 0xc0000005"),
                         {"msvcp140.dll": "14.16.27033.0", "onnxruntime.dll": "1.10.2205.4"},
                         Path("engines/piper"), "samvada voices add en", "AMD64")
    text = "\n".join(lines)
    assert "14.16.27033.0" in lines[0] and "vc_redist.x64.exe" in lines[0]
    assert f"rename {Path('engines/piper')}, then install the engine again: samvada voices add en" in lines[1]
    assert "1.10.2205.4" in text and "do not delete" in text
    assert "Event Viewer" in lines[-1]


def test_advice_without_the_c_runtime_on_arm():
    lines = loads.advice(loads.Load("failed", "ImportError: DLL load failed"), {}, Path("e"),
                         "samvada voices add en", "ARM64")
    assert "not installed" in lines[0] and "vc_redist.arm64.exe" in lines[0]
    assert not any("onnxruntime.dll" in line or "Event Viewer" in line for line in lines)


def test_a_missing_package_does_not_blame_windows():
    lines = loads.advice(loads.Load("failed", "ModuleNotFoundError: No module named 'onnxruntime'"),
                         {"msvcp140.dll": "14.16.27033.0"}, Path("e"), "samvada voices add en", "AMD64")
    assert lines == ["rename e, then install the engine again: samvada voices add en"]


def _doctor(env, monkeypatch, load):
    tried = []

    def check(cmd, e, cwd=None, code=loads.LOAD):
        tried.append(cmd)
        return load

    for k, v in env.vars.items():  # doctor runs in this process: the fake PATH (its player) and
        monkeypatch.setenv(k, v)   # folders, never this machine's (a CI runner has no player)
    monkeypatch.setattr(loads, "wanted", lambda: True)
    monkeypatch.setattr(loads, "check", check)
    monkeypatch.setattr(loads, "system32", lambda e: {"msvcp140.dll": "14.16.27033.0"})
    for m in env.voices.glob("*.onnx"):
        m.with_name(m.name + ".json").write_text("{}", encoding="utf-8")
    lines = []
    status = doctor.run(State(paths.state_dir(env.vars), session_key(env.vars)), env.vars, lines.append)
    return status, "\n".join(lines), tried


def test_doctor_names_the_crash_and_the_way_out(env, monkeypatch):
    status, text, tried = _doctor(env, monkeypatch, loads.Load("crashed", "exit 0xc0000005"))
    assert status == 1
    assert "engine piper: its ONNX Runtime crashes on this PC (exit 0xc0000005)" in text
    assert text.count("vc_redist") == len(tried) and "piper: its ONNX Runtime crashes on this PC (see above)" in text
    assert len(tried) == len({tuple(c) for c in tried})  # each engine once, not each language


def test_doctor_says_nothing_when_it_loads(env, monkeypatch):
    status, text, _ = _doctor(env, monkeypatch, loads.Load("ok"))
    assert status == 0 and "ONNX Runtime" not in text
