r"""Compile windows-curses for the Windows arm64 bundle: the voice picker's full screen (DESIGN 8.2).

    uv run python release/build_curses.py [--out DIR] [--work DIR] [--src DIR]

Python on Windows has no curses; windows-curses (PDCurses) gives it one, but PyPI has its wheels
for win32 and win_amd64 only, and no sdist. This builds it from upstream git at the release
tag's commit, with the PDCurses submodule at the commit that tag records, as upstream's
build-wheels.bat does: PDCurses first (nmake, wide and UTF-8, a static library), then the
extension (pip wheel) for a standalone CPython of the same system and arch as the Python that
runs this. The wheel goes in --out, the same wheelhouse build_wheels.py fills, for
`bundle.py --wheelhouse`. The pin is bundle.WINDOWS_CURSES.

A separate script, not a package in build_wheels.py: the release pipeline caches the engine
wheels on build_wheels.py's own hash, and a fresh piper-tts compile does not link on today's
runner (espeak-ng's ucd.lib lands in a per-configuration Release\ folder); this one is small
and is compiled on every run.

Needs MSVC with the ARM64 tools first on PATH (not Git Bash), nmake, git. Network is used here,
never in the bundle.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_wheels  # noqa: E402  (checkout: a clone checked at its commit)
import bundle  # noqa: E402  (the same Python choice and helpers as the bundle)

NAME = "windows-curses"
VERSION = bundle.WINDOWS_CURSES.split("==", 1)[1]
# tag v2.4.2
SOURCE = ("2.4.2", "https://github.com/zephyrproject-rtos/windows-curses",
          "d08ac00b1d16b4dac2f8db9c2b41da01f9130ada")
# the PDCurses commit the tag's tree records; checked after the submodule update
PDCURSES = "5c62af03e9a05e3a3ae8c8354c1234b772dcf4b0"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=bundle.SCRATCH / "wheelhouse")
    ap.add_argument("--work", type=Path, default=bundle.SCRATCH / "wheel-build")
    ap.add_argument("--src", type=Path, help="where the git source is cloned (default: under --work)")
    a = ap.parse_args()
    if not bundle.WINDOWS:
        sys.exit("build_curses: windows-curses is for Windows only")
    want, repo, commit = SOURCE
    if want != VERSION:
        sys.exit(f"build_curses: bundle.WINDOWS_CURSES is {VERSION}, SOURCE has {want}: update both")
    a.out.mkdir(parents=True, exist_ok=True)
    have = [w for w in a.out.glob(f"windows_curses-{VERSION}-*.whl")]
    if have:
        print(f"build_curses: {have[0].name} (already built)")
        return 0
    venv = a.work / f"venv-{bundle.plat()}"
    if not venv.exists():
        bundle.run(["uv", "venv", "--python", bundle.python_request(), venv])
    py = venv / "Scripts" / "python.exe"
    bundle.run(["uv", "pip", "install", "--quiet", "--python", py, "pip"])
    bundle.run([py, "-c", "import sysconfig; print('build_curses: compiling for', sysconfig.get_platform())"])

    src = build_wheels.checkout(repo, commit, (a.src or a.work / "src") / NAME)
    bundle.run(["git", "-C", src, "submodule", "update", "--init", "--force", "--", "PDCurses"])
    head = bundle.run(["git", "-C", src / "PDCurses", "rev-parse", "HEAD"], capture_output=True,
                      text=True, encoding="utf-8", errors="replace").stdout.strip()
    if head != PDCURSES:
        sys.exit(f"build_curses: PDCurses is at {head}, not {PDCURSES}")
    # The Makefile names no machine for a static library: MSVC's ARM64 cl makes ARM64 objects.
    wincon = src / "PDCurses" / "wincon"
    subprocess.run(["nmake", "-nologo", "-f", "Makefile.vc", "clean"], cwd=wincon)  # may find nothing
    bundle.run(["nmake", "-nologo", "-f", "Makefile.vc", "WIDE=y", "UTF8=y"], cwd=wincon)
    bundle.run([py, "-m", "pip", "wheel", "--no-deps", "--no-binary", NAME, "--wheel-dir", a.out, src])

    built = sorted(a.out.glob(f"windows_curses-{VERSION}-*.whl"))
    if not built or built[0].name.endswith("-none-any.whl"):
        sys.exit(f"build_curses: no native windows-curses wheel in {a.out}")
    print(f"build_curses: {bundle.sha256(built[0])}  {built[0].name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
