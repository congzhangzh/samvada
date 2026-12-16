"""Does an engine's ONNX Runtime load on this Windows PC? `samvada doctor` asks, and advises.

On some PCs `import onnxruntime` kills the engine's Python (an access violation: no Python
error, only silence). Loading it once in a child process, the way the engine starts, shows that.
The advice names what lies in System32 and what to try, as facts, not as a verdict: which library
crashed is in Windows' own event log. Nothing here changes a file.

System32's onnxruntime.dll is part of Windows (microsoft/onnxruntime#11799), so it is never to be
deleted; ONNX Runtime's Python module has the whole runtime built in and does not import that
file. It does take the Visual C++ runtime (msvcp140.dll) from System32.
"""

from __future__ import annotations

import os
import platform
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

TIMEOUT = 60  # seconds: a cold first load on a slow disk
LOAD = "import onnxruntime"
EVENT_LOG = ("which library crashed: Event Viewer > Windows Logs > Application, the newest "
             "\"Application Error\" of python.exe, \"Faulting module\"")


@dataclass
class Load:
    state: str  # ok, crashed (the process died), failed (a Python error), unknown (not tried)
    detail: str = ""


def wanted() -> bool:
    return sys.platform == "win32"


def check(cmd: list[str], env: Mapping[str, str], cwd: Path | None = None, code: str = LOAD) -> Load:
    """Load ONNX Runtime with the engine's own command (`<python> -s -m <module>`) and
    environment. An engine that is a program on PATH has no Python to ask: unknown."""
    if "-m" not in cmd:
        return Load("unknown")
    try:
        r = subprocess.run([*cmd[:cmd.index("-m")], "-c", code], cwd=cwd,
                           env={**env, "PYTHONUTF8": "1"}, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as e:
        return Load("unknown", type(e).__name__)
    if r.returncode == 0:
        return Load("ok")
    if r.returncode < 0 or r.returncode >= 0xC0000000:  # a signal; an NTSTATUS error
        return Load("crashed", f"exit {r.returncode:#x}" if r.returncode > 0 else f"signal {-r.returncode}")
    lines = [line.strip() for line in r.stderr.splitlines() if line.strip()]
    return Load("failed", lines[-1][:200] if lines else f"exit {r.returncode}")


def file_version(path: Path) -> str | None:
    """A Windows file's version (1.10.2205.4), or None."""
    import ctypes
    try:
        api = ctypes.WinDLL("version")
        size = api.GetFileVersionInfoSizeW(str(path), None)
        buf = ctypes.create_string_buffer(size)
        info, n = ctypes.c_void_p(), ctypes.c_uint()
        if not (size and api.GetFileVersionInfoW(str(path), 0, size, buf)
                and api.VerQueryValueW(buf, "\\", ctypes.byref(info), ctypes.byref(n)) and n.value >= 16):
            return None
        ms, ls = (ctypes.c_uint32 * 4).from_address(info.value)[2:4]
    except (AttributeError, OSError):
        return None
    return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"


def system32(env: Mapping[str, str] = os.environ) -> dict[str, str | None]:
    """The libraries in question that System32 has: {name: version}."""
    d = Path(env.get("SystemRoot") or r"C:\Windows") / "System32"
    return {n: file_version(d / n) for n in ("msvcp140.dll", "onnxruntime.dll") if (d / n).is_file()}


def advice(load: Load, found: Mapping[str, str | None], folder: Path, add: str, machine: str) -> list[str]:
    """What to tell the owner, the likeliest help first. `found` is system32()'s answer, `folder`
    the engine's; `add` installs it, but leaves a folder that looks whole alone: hence the rename."""
    again = f"rename {folder}, then install the engine again: {add}"
    if load.state == "failed" and "No module named" in load.detail:  # its files, not Windows
        return [again]
    arch = "arm64" if machine.lower() in ("arm64", "aarch64") else "x64"
    url = f"https://aka.ms/vc14/vc_redist.{arch}.exe"
    if "msvcp140.dll" in found:
        step = (f"Microsoft's Visual C++ runtime here is {found['msvcp140.dll'] or 'of unknown version'};"
                f" an old one can cause this: install the newest, {url}")
    else:
        step = f"Microsoft's Visual C++ runtime is not installed, and the engine needs it: {url}"
    out = [step, f"if that does not help, {again}"]
    if "onnxruntime.dll" in found:
        out.append(f"System32 also has an onnxruntime.dll ({found['onnxruntime.dll'] or 'version unknown'}):"
                   " it is part of Windows, do not delete or replace it")
    if load.state == "crashed":
        out.append(EVENT_LOG)
    return out


def machine() -> str:
    return platform.machine()
