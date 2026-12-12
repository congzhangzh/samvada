r"""Compile the engine packages that PyPI has no wheel for on this system (DESIGN 8.2).

    uv run python release/build_wheels.py [--out DIR] [--work DIR] [--src DIR] [PACKAGE ...]

On Windows arm64, piper-tts (C, links espeak-ng), pyopenjtalk-plus (C++, OpenJTalk) and
sudachipy (Rust) publish only sources, and windows-curses (C, PDCurses: the picker's screen)
publishes not even those (its wheels are win32/win_amd64 only). This builds each at the version
pinned in src/samvada/locks/ (windows-curses: bundle.WINDOWS_CURSES), for a standalone CPython of the same system and arch as the Python that
runs this (bundle.python_request), and puts the wheels in --out for `bundle.py --wheelhouse`.

Each comes from its sdist, except where the sdist cannot build the native part (SOURCES: the
piper-tts sdist has no CMakeLists.txt and no espeakbridge.c, so it would make a pure-Python
wheel without espeak-ng; it is built from upstream git at the release tag's commit instead;
windows-curses has no sdist at all: its git tag, with the PDCurses submodule at its pinned
commit, PDCurses compiled first with nmake as upstream's build-wheels.bat does).
A wheel tagged none-any is refused: every package here has native code.

Windows keeps paths under 260 characters (MAX_PATH): CMake's try-compile objects under pip's
temp folder went past it (rc2: espeak-ng's configure, cl.exe C1083). Git sources are cloned
into --src, which should be short (CI: C:\s), and built in place; CI also sets TEMP short.

Needs the system's compilers: MSVC with the ARM64 tools (from a shell where MSVC comes first
on PATH: not Git Bash, whose /usr/bin/link.exe is coreutils' link), CMake (pulled as a build
dependency), Rust for sudachipy, git. Network is used here, never in the bundle.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bundle  # noqa: E402  (the same Python choice and helpers as the bundle)

DEFAULT = ["piper-tts", "pyopenjtalk-plus", "sudachipy", "windows-curses"]

# name -> (version it must be, git repo, commit); the commit is the one the version's tag points at
SOURCES = {
    # tag v1.8.0 (its CMakeLists pins espeak-ng 724808c)
    "piper-tts": ("1.8.0", "https://github.com/OHF-voice/piper1-gpl", "639388b6317fc4731e91d53da42aea68fd4166ff"),
    # tag v2.4.2
    "windows-curses": ("2.4.2", "https://github.com/zephyrproject-rtos/windows-curses",
                       "d08ac00b1d16b4dac2f8db9c2b41da01f9130ada"),
}

# name -> {submodule path: the commit the tag's tree records for it}; checked after the update
SUBMODULES = {
    "windows-curses": {"PDCurses": "5c62af03e9a05e3a3ae8c8354c1234b772dcf4b0"},
}

# Pins that live outside src/samvada/locks/ (not an engine: the bundle's own lib/)
EXTRA_PINS = {"windows-curses": bundle.WINDOWS_CURSES.split("==", 1)[1]}


def checkout(repo: str, commit: str, where: Path) -> Path:
    if not (where / ".git").is_dir():
        where.parent.mkdir(parents=True, exist_ok=True)
        bundle.run(["git", "clone", "--filter=blob:none", "--no-checkout", repo, where])
    bundle.run(["git", "-C", where, "checkout", "--quiet", "--force", commit])
    head = bundle.run(["git", "-C", where, "rev-parse", "HEAD"], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout.strip()
    if head != commit:
        sys.exit(f"build_wheels: {where} is at {head}, not {commit}")
    return where


def submodules(name: str, where: Path) -> None:
    """The submodules at the commits the tag records, each checked."""
    for path, commit in SUBMODULES.get(name, {}).items():
        bundle.run(["git", "-C", where, "submodule", "update", "--init", "--force", "--", path])
        head = bundle.run(["git", "-C", where / path, "rev-parse", "HEAD"], capture_output=True,
                          text=True, encoding="utf-8", errors="replace").stdout.strip()
        if head != commit:
            sys.exit(f"build_wheels: {name}: submodule {path} is at {head}, not {commit}")


def prebuild(name: str, where: Path) -> None:
    """What a package's setup.py expects built before it runs: windows-curses links PDCurses'
    static library (PDCurses/wincon/pdcurses.lib), wide and UTF-8, as build-wheels.bat makes
    it. The Makefile names no machine: MSVC's ARM64 cl (first on PATH) makes ARM64 objects."""
    if name == "windows-curses":
        wincon = where / "PDCurses" / "wincon"
        subprocess.run(["nmake", "-nologo", "-f", "Makefile.vc", "clean"], cwd=wincon)  # may find nothing
        bundle.run(["nmake", "-nologo", "-f", "Makefile.vc", "WIDE=y", "UTF8=y"], cwd=wincon)


def pinned(name: str) -> str:
    if name in EXTRA_PINS:
        return EXTRA_PINS[name]
    for lock in sorted((bundle.ROOT / "src/samvada/locks").glob("*.txt")):
        for line in lock.read_text(encoding="utf-8").splitlines():
            m = re.match(rf"^{re.escape(name)}==([^\s;]+)", line, re.I)
            if m:
                return m.group(1)
    sys.exit(f"build_wheels: {name} is not pinned in src/samvada/locks/")


# espeak-ng (built by piper-tts, pinned at 724808c) asks `#if __has_include_next(<unistd.h>)`
# in src/include/compat/unistd.h:22 (and endian.h:23): a GCC/Clang built-in MSVC does not have.
# Older MSVC let it pass; MSVC of Visual Studio 18 stops on it (C7780 "function-like macro
# '__has_include_next' is not defined", 20261117.2's dry run). cl's /D cannot define a
# function-like macro, so a header forced in with /FI through cl's own CL variable, for the
# piper-tts build only, reads it as 0: the shims then include nothing, as they did before.
MSVC_SHIM = """/* samvada release/build_wheels.py: see MSVC_SHIM there */
#if defined(_MSC_VER) && !defined(__clang__) && !defined(__has_include_next)
#define __has_include_next(x) 0
#endif
"""
NEEDS_SHIM = {"piper-tts"}


def build_env(name: str, work: Path) -> dict[str, str] | None:
    """The environment for building `name`: on Windows, piper-tts gets MSVC_SHIM forced in."""
    if not (bundle.WINDOWS and name in NEEDS_SHIM):
        return None
    shim = work / "msvc-has-include-next.h"
    shim.parent.mkdir(parents=True, exist_ok=True)
    shim.write_text(MSVC_SHIM, encoding="utf-8")
    env = dict(os.environ)
    env["CL"] = f"/FI{shim} {env.get('CL', '')}".strip()
    print(f"build_wheels: {name}: CL={env['CL']}", flush=True)
    return env


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("packages", nargs="*", default=DEFAULT)
    ap.add_argument("--out", type=Path, default=bundle.SCRATCH / "wheelhouse")
    ap.add_argument("--work", type=Path, default=bundle.SCRATCH / "wheel-build")
    ap.add_argument("--src", type=Path, help="where git sources are cloned (default: under --work)")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    venv = a.work / f"venv-{bundle.plat()}"
    if not venv.exists():
        bundle.run(["uv", "venv", "--python", bundle.python_request(), venv])
    py = venv / ("Scripts/python.exe" if bundle.WINDOWS else "bin/python")
    bundle.run(["uv", "pip", "install", "--quiet", "--python", py, "pip"])
    bundle.run([py, "-c", "import sysconfig; print('build_wheels: compiling for', sysconfig.get_platform())"])
    for name in a.packages:
        version = pinned(name)
        have = [w for w in a.out.glob("*.whl")
                if w.name.lower().startswith(f"{name.replace('-', '_')}-{version}-".lower())]
        if have:
            print(f"build_wheels: {name}=={version}: {have[0].name} (cached)")
            continue
        if name in SOURCES:
            want, repo, commit = SOURCES[name]
            if want != version:
                sys.exit(f"build_wheels: {name} is locked at {version}, SOURCES has {want}: update both")
            spec = checkout(repo, commit, (a.src or a.work / "src") / name)
            submodules(name, spec)
            prebuild(name, spec)
        else:
            spec = f"{name}=={version}"
        bundle.run([py, "-m", "pip", "wheel", "--no-deps", "--no-binary", name,
                    "--wheel-dir", a.out, spec], env=build_env(name, a.work))
    bad = [w.name for w in a.out.glob("*.whl") if w.name.endswith("-none-any.whl")]
    if bad:
        sys.exit(f"build_wheels: built without native code (refused): {', '.join(bad)}")
    for w in sorted(a.out.glob("*.whl")):
        print(f"build_wheels: {bundle.sha256(w)}  {w.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
