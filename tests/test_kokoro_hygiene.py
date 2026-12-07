"""The Kokoro engine's housekeeping: jieba's cache in Samvada's cache folder, not the temp
folder; an engine installed with uv comes with its bytecode compiled."""

from __future__ import annotations

import os
import subprocess
import sys
from collections import namedtuple
from pathlib import Path

import pytest

from samvada import engines, packs

from test_kokoro import FAKE_KOKORO, model, own

FAKE_JIEBA = "class _T:\n    tmp_dir = None\ndt = _T()\n"
# Says where jieba will keep its cache, at the first sentence (when jieba would load).
FAKE_MISAKI_ZH = '''
import jieba
class ZHG2P:
    def __init__(self, version=None): self.v = version
    def __call__(self, text): return (f"jieba-cache={jieba.dt.tmp_dir} " + text, None)
'''


def test_jiebas_cache_is_in_samvadas_cache_folder(env):
    d = Path(env.vars["XDG_DATA_HOME"]) / "samvada" / "engines" / "kokoro"
    for path, text in {"kokoro_onnx/__init__.py": FAKE_KOKORO, "jieba/__init__.py": FAKE_JIEBA,
                       "misaki/__init__.py": "", "misaki/zh.py": FAKE_MISAKI_ZH}.items():
        (d / path).parent.mkdir(parents=True, exist_ok=True)
        (d / path).write_text(text, encoding="utf-8")
    m11 = model(env.tmp / "kzh", "v1.1-zh", ["zf_001"], config=True)
    own(env, f'[zh]\nengine = "kokoro"\nmodel = "{m11}"\nstyle = "zf_001"\n')
    cache = Path(env.vars["HOME"]) / "c"
    r = env.run("speak", "zh", "你好", XDG_CACHE_HOME=str(cache))
    assert r.returncode == 0, r.stderr
    log = [l for l in env.lines() if l.startswith("kokoro ")]
    assert log == [f"kokoro kokoro-v1.1-zh.onnx zf_001 ph cfg=yes jieba-cache={cache / 'samvada'} 你好"]
    assert (cache / "samvada").is_dir()


def test_an_engine_installed_with_uv_has_its_bytecode(tmp_path, monkeypatch):
    cmds = []

    def run(cmd, *a, **k):
        cmds.append(cmd)
        Path(cmd[cmd.index("--target") + 1]).mkdir(parents=True)
        return subprocess.CompletedProcess(cmd, 0)
    monkeypatch.setattr(packs.shutil, "which", lambda name, *a, **k: "/fake/uv" if name == "uv" else None)
    monkeypatch.setattr(packs.subprocess, "run", run)
    packs.install_engine("kokoro", tmp_path, log=lambda *a: None)
    assert cmds and cmds[0][:3] == ["/fake/uv", "pip", "install"]
    assert "--compile-bytecode" in cmds[0]
    assert (tmp_path / "kokoro" / ".python").is_file()


def _too_new(monkeypatch):
    version = namedtuple("version_info", "major minor micro releaselevel serial")
    monkeypatch.setattr(packs.sys, "version_info", version(3, 15, 0, "alpha", 8))


def test_on_a_python_too_new_for_onnxruntime_an_engine_gets_its_own(tmp_path, monkeypatch):
    """Seen on Fedora, 2026-12-02: uv put Samvada on Python 3.15 (uv ignores the upper bound of
    requires-python), which has no onnxruntime. Option B (the owner, 2026-12-02): the engine
    is installed for, and runs on, uv's own Python 3.14."""
    own = tmp_path / "uv-python" / "bin" / "python3.14"
    own.parent.mkdir(parents=True)
    own.write_text("", encoding="utf-8")
    cmds = []

    def run(cmd, *a, **k):
        cmds.append(cmd)
        if cmd[1:3] == ["python", "find"]:
            ok = any(c[1:3] == ["python", "install"] for c in cmds)  # found once installed
            return subprocess.CompletedProcess(cmd, 0 if ok else 2, f"{own}\n" if ok else "", "")
        if cmd[1:3] == ["python", "install"]:
            return subprocess.CompletedProcess(cmd, 0)
        if cmd[0] == str(own):
            return subprocess.CompletedProcess(cmd, 0, "3.14\n", "")
        Path(cmd[cmd.index("--target") + 1], "kokoro_onnx").mkdir(parents=True)
        return subprocess.CompletedProcess(cmd, 0)
    _too_new(monkeypatch)
    monkeypatch.setattr(packs.shutil, "which", lambda name, *a, **k: "/fake/uv" if name == "uv" else None)
    monkeypatch.setattr(packs.subprocess, "run", run)
    d = packs.install_engine("kokoro", tmp_path / "engines", log=lambda *a: None)
    install = next(c for c in cmds if c[1:3] == ["pip", "install"])
    assert install[install.index("--python") + 1] == str(own)
    assert ["--no-bin", "3.14"] == next(c for c in cmds if c[1:3] == ["python", "install"])[-2:]
    assert (d / ".python").read_text(encoding="utf-8") == "3.14\n"
    assert packs.engine_ok(d) and packs.engine_interpreter(d) == str(own)
    cmd, extra = engines.engine_cmd("kokoro", {"SAMVADA_ENGINES": str(tmp_path / "engines")})
    assert cmd[:3] == [str(own), "-s", "-m"]
    samvada_root = str(Path(packs.__file__).resolve().parent.parent)
    assert extra["PYTHONPATH"].split(os.pathsep) == [str(d), samvada_root]
    env = {"SAMVADA_ENGINES": str(tmp_path / "engines"), "PATH": ""}
    assert engines.engine_where("kokoro", env) == "samvada"
    own.unlink()  # its Python gone: the engine is no longer whole, and is reinstalled
    assert not packs.engine_ok(d) and packs.engine_interpreter(d) == packs.sys.executable
    assert engines.engine_where("kokoro", env) == "broken"


def test_without_uv_a_python_too_new_says_how_to_fix_it(tmp_path, monkeypatch):
    _too_new(monkeypatch)
    monkeypatch.setattr(packs.shutil, "which", lambda *a, **k: None)
    monkeypatch.setattr(packs.subprocess, "run", lambda *a, **k: pytest.fail("must not install"))
    with pytest.raises(packs.PackError, match=r"Python 3\.14 or older \(this is 3\.15\).*uv"):
        packs.install_engine("kokoro", tmp_path, log=lambda *a: None)


def test_on_its_own_python_an_engine_runs_like_before(tmp_path, monkeypatch):
    d = tmp_path / "engines" / "piper"
    (d / "piper").mkdir(parents=True)
    (d / ".python").write_text(f"{sys.version_info.major}.{sys.version_info.minor}\n", encoding="utf-8")
    cmd, extra = engines.engine_cmd("piper", {"SAMVADA_ENGINES": str(tmp_path / "engines"), "PATH": ""})
    assert cmd == [sys.executable, "-s", "-m", "piper"] and extra == {"PYTHONPATH": str(d)}


def test_an_engine_replaced_for_another_python_is_kept(tmp_path, monkeypatch):
    """The owner, 2026-12-02: never delete an engine; the old one moves to engines-backups."""
    root = tmp_path / "engines"
    old = root / "kokoro"
    (old / "kokoro_onnx").mkdir(parents=True)
    (old / ".python").write_text("3.15\n", encoding="utf-8")

    def run(cmd, *a, **k):
        Path(cmd[cmd.index("--target") + 1], "kokoro_onnx").mkdir(parents=True)
        return subprocess.CompletedProcess(cmd, 0)
    monkeypatch.setattr(packs.shutil, "which", lambda name, *a, **k: "/fake/uv" if name == "uv" else None)
    monkeypatch.setattr(packs.subprocess, "run", run)
    said = []
    packs.install_engine("kokoro", root, log=said.append)
    assert packs.engine_ok(root / "kokoro")
    [slot] = (tmp_path / "engines-backups").iterdir()
    assert (slot / "kokoro" / ".python").read_text(encoding="utf-8") == "3.15\n"
    assert any(str(slot / "kokoro") in line for line in said)
    packs.install_engine("kokoro", root, log=said.append)  # already fine: nothing moves
    assert len(list((tmp_path / "engines-backups").iterdir())) == 1


def _fake_engine(root, engine, python, pins):
    d = root / engine
    (d / packs.ENGINE_PACKAGE.get(engine, "piper")).mkdir(parents=True)
    if python:
        (d / ".python").write_text(f"{python}\n", encoding="utf-8")
    if pins:
        (d / ".pins").write_text(f"{pins}\n", encoding="utf-8")
    return d


def test_an_upgrade_never_keeps_an_engine_made_for_another_python(tmp_path, monkeypatch):
    """Boss Cong, 2026-12-07: "if I upgrade the old one, will its engine still be the old one?"
    It was: Kokoro was checked for its folder alone, so after Samvada moved to another Python it
    kept loading a numpy built for the old one. Now it is broken: never run, reinstalled."""
    here = f"{sys.version_info.major}.{sys.version_info.minor}"
    root = tmp_path / "engines"
    env = {"SAMVADA_ENGINES": str(root), "PATH": ""}
    d = _fake_engine(root, "kokoro", "3.9", packs._pins("kokoro"))
    assert packs.engine_state(d) == "broken"
    assert engines.engine_where("kokoro", env) == "broken"
    assert not engines.can_run("broken")
    assert engines._py_engine_cmd("kokoro", env) is None or engines._py_engine_cmd("kokoro", env)[0][0] != str(d)
    (d / ".python").write_text(f"{here}\n", encoding="utf-8")
    assert packs.engine_state(d) == "ok" and engines.engine_where("kokoro", env) == "samvada"


def test_new_pins_make_an_engine_stale_and_voices_add_refreshes_it(tmp_path, monkeypatch):
    here = f"{sys.version_info.major}.{sys.version_info.minor}"
    root = tmp_path / "engines"
    d = _fake_engine(root, "piper", here, "0123456789abcdef")  # an older Samvada's pins
    assert packs.engine_state(d) == "stale"
    old = _fake_engine(tmp_path / "older", "kokoro", None, None)  # made before any marker
    assert packs.engine_state(old) == "stale"
    by_hand = _fake_engine(tmp_path / "older", "voicevox", None, None)  # no lock: never refreshed
    assert packs.engine_state(by_hand) == "ok"
    cmds = []

    def run(cmd, *a, **k):
        cmds.append(cmd)
        Path(cmd[cmd.index("--target") + 1], "piper").mkdir(parents=True)
        return subprocess.CompletedProcess(cmd, 0)
    monkeypatch.setattr(packs.shutil, "which", lambda name, *a, **k: "/fake/uv" if name == "uv" else None)
    monkeypatch.setattr(packs.subprocess, "run", run)
    packs.install_engine("piper", root, log=lambda *a: None)
    assert cmds and packs.engine_state(root / "piper") == "ok"
    assert (root / "piper" / ".pins").read_text(encoding="utf-8").strip() == packs._pins("piper")
    [kept] = (tmp_path / "engines-backups").iterdir()  # the stale one, kept
    assert (kept / "piper" / ".pins").read_text(encoding="utf-8") == "0123456789abcdef\n"
