r"""Compile the engine packages that PyPI has no wheel for on this system (DESIGN 8.2).

    uv run python release/build_wheels.py [--out DIR] [--work DIR] [--src DIR] [PACKAGE ...]

On Windows arm64, piper-tts (C, links espeak-ng), pyopenjtalk-plus (C++, OpenJTalk) and
sudachipy (Rust) publish only sources. This builds each at the version pinned in
src/samvada/locks/, for a standalone CPython of the same system and arch as the Python that
runs this (bundle.python_request), and puts the wheels in --out for `bundle.py --wheelhouse`.

Each comes from its sdist, except where the sdist cannot build the native part (SOURCES: the
piper-tts sdist has no CMakeLists.txt and no espeakbridge.c, so it would make a pure-Python
wheel without espeak-ng; it is built from upstream git at the release tag's commit instead).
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
import shutil
import stat
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bundle  # noqa: E402  (the same Python choice and helpers as the bundle)

DEFAULT = ["piper-tts", "pyopenjtalk-plus", "sudachipy"]

# name -> (version it must be, git repo, commit); the commit is the one the version's tag points at
SOURCES = {
    # tag v1.8.0 (its CMakeLists pins espeak-ng 724808c)
    "piper-tts": ("1.8.0", "https://github.com/OHF-voice/piper1-gpl", "639388b6317fc4731e91d53da42aea68fd4166ff"),
}


def checkout(repo: str, commit: str, where: Path) -> Path:
    if not (where / ".git").is_dir():
        where.parent.mkdir(parents=True, exist_ok=True)
        bundle.run(["git", "clone", "--filter=blob:none", "--no-checkout", repo, where])
    bundle.run(["git", "-C", where, "checkout", "--quiet", "--force", commit])
    head = bundle.run(["git", "-C", where, "rev-parse", "HEAD"], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout.strip()
    if head != commit:
        sys.exit(f"build_wheels: {where} is at {head}, not {commit}")
    return where


def pinned(name: str) -> str:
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

# piper-tts links espeak-ng's ucd.lib at a single-configuration path (its CMakeLists.txt:
# .../ucd-tools/ucd.lib). Its build needs scikit-build unpinned, and the release of it pip
# takes today hands the build to scikit-build-core, which on Windows picks the Visual Studio
# generator unless CMAKE_GENERATOR says otherwise; Visual Studio puts the library in a
# per-configuration Release\ folder, and the link fails (LNK1181, 20261212.1's dry run). Ninja
# (in piper-tts's own build requirements) is single-configuration, as the November build was;
# the espeak-ng external project inherits the generator. MSVC's ARM64 cl is first on PATH.
NEEDS_NINJA = {"piper-tts"}

# piper-tts's setup.py lists espeak-ng-data's files (a glob of src/piper/espeak-ng-data) when
# it is imported, before CMake runs; CMake makes that folder (its copy_espeak_ng_data target).
# From a fresh checkout the glob finds nothing and the wheel has no espeak-ng-data: espeak-ng
# then falls back to the path compiled into espeakbridge, inside the build tree, so it speaks
# on the machine that built it and nowhere else (20261212.3: the dry run compiled and passed,
# the tag run took the same wheel from the cache onto a clean runner and Piper en/fr failed).
# A first build makes the folder; the second, the real one, packs it, from a clean build/: the
# second's scikit-build-core deletes the first's build tree with a plain shutil.rmtree, and
# Windows refuses to delete a read-only file, as git makes the packs of the espeak-ng clone in
# it (WinError 5, 20261212.4's dry run and tag run). remove_tree deletes it before that.
PREBUILD = {"piper-tts": "src/piper/espeak-ng-data"}
# A file each wheel must hold, or it is refused (also a cached one).
MUST_HOLD = {"piper-tts": "piper/espeak-ng-data/phontab"}


def missing(name: str, wheel: Path) -> str | None:
    """What `wheel` lacks of MUST_HOLD, or None."""
    want = MUST_HOLD.get(name)
    if want is None:
        return None
    with zipfile.ZipFile(wheel) as z:
        return None if want in z.namelist() else want


def remove_tree(folder: Path) -> None:
    """Delete `folder`, read-only files too (Windows keeps those unless made writable first)."""
    if not folder.is_dir():
        return
    for root, _, files in os.walk(folder):
        for f in files:
            p = os.path.join(root, f)
            if not os.path.islink(p):
                os.chmod(p, stat.S_IREAD | stat.S_IWRITE)
    shutil.rmtree(folder)


def build_env(name: str, work: Path) -> dict[str, str] | None:
    """The environment for building `name`: on Windows, piper-tts gets MSVC_SHIM forced in and
    the Ninja generator (NEEDS_NINJA)."""
    if not (bundle.WINDOWS and name in NEEDS_SHIM | NEEDS_NINJA):
        return None
    env = dict(os.environ)
    if name in NEEDS_SHIM:
        shim = work / "msvc-has-include-next.h"
        shim.parent.mkdir(parents=True, exist_ok=True)
        shim.write_text(MSVC_SHIM, encoding="utf-8")
        env["CL"] = f"/FI{shim} {env.get('CL', '')}".strip()
        print(f"build_wheels: {name}: CL={env['CL']}", flush=True)
    if name in NEEDS_NINJA:
        env["CMAKE_GENERATOR"] = "Ninja"
        print(f"build_wheels: {name}: CMAKE_GENERATOR=Ninja", flush=True)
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
            if lack := missing(name, have[0]):
                sys.exit(f"build_wheels: {have[0].name} (cached) has no {lack}: refused; build it again")
            print(f"build_wheels: {name}=={version}: {have[0].name} (cached)")
            continue
        if name in SOURCES:
            want, repo, commit = SOURCES[name]
            if want != version:
                sys.exit(f"build_wheels: {name} is locked at {version}, SOURCES has {want}: update both")
            spec = checkout(repo, commit, (a.src or a.work / "src") / name)
        else:
            spec = f"{name}=={version}"
        env = build_env(name, a.work)
        made = PREBUILD.get(name)
        if made and isinstance(spec, Path) and not (spec / made).is_dir():
            print(f"build_wheels: {name}: a first build, to make {made}", flush=True)
            bundle.run([py, "-m", "pip", "wheel", "--no-deps", "--no-binary", name,
                        "--wheel-dir", a.work / "first-build", spec], env=env)
            if not (spec / made).is_dir():
                sys.exit(f"build_wheels: {name}: the first build did not make {made}")
        if made and isinstance(spec, Path):
            remove_tree(spec / "build")
        bundle.run([py, "-m", "pip", "wheel", "--no-deps", "--no-binary", name,
                    "--wheel-dir", a.out, spec], env=env)
        built = [w for w in a.out.glob("*.whl")
                 if w.name.lower().startswith(f"{name.replace('-', '_')}-{version}-".lower())]
        for w in built:
            if lack := missing(name, w):
                sys.exit(f"build_wheels: {w.name} has no {lack}: refused")
    bad = [w.name for w in a.out.glob("*.whl") if w.name.endswith("-none-any.whl")]
    if bad:
        sys.exit(f"build_wheels: built without native code (refused): {', '.join(bad)}")
    for w in sorted(a.out.glob("*.whl")):
        print(f"build_wheels: {bundle.sha256(w)}  {w.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
