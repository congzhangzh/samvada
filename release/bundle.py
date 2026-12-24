"""Build the standalone bundle: Samvada with its own Python, engines and voice packs (DESIGN 8.2).

    uv run python release/bundle.py <version> [--langs en,zh,ja,fr] [--no-kokoro] [--out DIR]
                                              [--work DIR] [--cache DIR] [--wheelhouse DIR]
                                              [--test | --test-local]
    uv run python release/bundle.py --test-only ARCHIVE [--local] [--langs ...]

Two voice families: Piper (the package's own voices, every language) and Kokoro (en, zh, and fr
through the en model; its engine and full models, about 730 MB more). The bundle starts on the
built-in profile `kokoro` (BUNDLE.json `profile`), so Kokoro speaks en, zh and fr and Piper is
each one's fallback; `samvada profile use balanced` switches to Piper, `samvada voices pick`
picks any voice. --no-kokoro builds the Piper-only bundle.

Built on the system it is for, by a Python of that system: Linux x86_64 and arm64, macOS
arm64, Windows x86_64 and arm64. The platform is the running Python's build (sysconfig), not
the OS's: an x64 Python on Windows on ARM builds the x64 bundle. Windows arm64 has no PyPI
wheel for piper-tts, pyopenjtalk-plus and sudachipy, so the release pipeline compiles them
first and passes them with --wheelhouse; BUNDLE.json records each compiled wheel and its sha256.
It works with no network at all:
unpack it anywhere and run bin/samvada (bin\\samvada.cmd on Windows). Layout of
samvada-<version>-<os>-<arch>/:

    bin/samvada[.cmd] the launcher: sets the folders below, runs python -m samvada (Windows:
                      samvada.cmd, and samvada for Git Bash)
    python/           a standalone CPython (python-build-standalone, through uv); a .pth file in
                      its site-packages points to lib/, so an agent's hook can run python -m
                      samvada without the launcher (samvada then finds the folders by BUNDLE.json)
    lib/              samvada itself, from the wheel, and prompt_toolkit (the picker's screen)
    engines/<name>/   each engine's pinned requirements (separate: both install `piper`)
    voices/           the voice packs, verified against voices.lock
    VOICES.md         where every voice file came from (repo, commit, path)
    BUNDLE.json       what is inside and where it came from

A version is never overwritten: building one that exists stops. Heavy work goes in --work and
--cache (default under $SAMVADA_BUILD_DIR, else ~/.cache/samvada-build; never /tmp, which is
often tmpfs, i.e. RAM).

Tests unpack the archive in a new folder (so it must be relocatable) and speak every language
of the bundle into files: --test inside a container with no network and no Python on the image
(podman or docker, Linux); --test-local on this machine with every proxy pointed at a closed
port and the Hub in offline mode (macOS, Windows, where a container cannot run the bundle).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import sysconfig
import tarfile
import time
import tomllib
import wave
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON = "3.12"  # the engines' wheels (onnxruntime, tokenizers) are proven on it
SCRATCH = Path(os.environ.get("SAMVADA_BUILD_DIR") or Path.home() / ".cache" / "samvada-build")
WINDOWS = sys.platform == "win32"

LAUNCHER_SH = """#!/bin/sh
# Samvada standalone bundle: everything it needs is in this folder; no network needed.
here=$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)
export SAMVADA_VOICES="${SAMVADA_VOICES:-$here/voices}"
export SAMVADA_ENGINES="${SAMVADA_ENGINES:-$here/engines}"
export PYTHONPATH="$here/lib${PYTHONPATH:+:$PYTHONPATH}"
exec "$here/python/bin/python3" -s -m samvada "$@"
"""

# Windows: the same for Git Bash, where Claude Code runs its commands (it finds samvada.exe or
# samvada by name, never samvada.cmd). The folders come from the bundle itself (paths.bundle_root).
LAUNCHER_SH_WINDOWS = """#!/bin/sh
# Samvada standalone bundle, for Git Bash: everything it needs is in this folder; no network needed.
here=$(cd "$(dirname "$0")/.." && pwd)
PYTHONUTF8=1 exec "$here/python/python.exe" -s -m samvada "$@"
"""

LAUNCHER_CMD = """@echo off
rem Samvada standalone bundle: everything it needs is in this folder; no network needed.
setlocal
set "HERE=%~dp0.."
if not defined SAMVADA_VOICES set "SAMVADA_VOICES=%HERE%\\voices"
if not defined SAMVADA_ENGINES set "SAMVADA_ENGINES=%HERE%\\engines"
set "PYTHONPATH=%HERE%\\lib;%PYTHONPATH%"
set "PYTHONUTF8=1"
"%HERE%\\python\\python.exe" -s -m samvada %*
"""

# The bundle test: the real picker, keys down, up, q; exit 0 only when it drew the full screen
# and q ended it. On Windows in a console of its own, the keys put in its input; elsewhere the
# keys come through a pipe (a runner has no terminal).
PICKER_CHECK = """
import ctypes, sys, threading, time
from samvada import cli, pick
drawn, opened = [], pick._screen
def press():
    from ctypes import wintypes as w
    from prompt_toolkit.win32_types import INPUT_RECORD, STD_INPUT_HANDLE
    k = ctypes.windll.kernel32
    k.GetStdHandle.restype = w.HANDLE
    k.WriteConsoleInputW.argtypes = [w.HANDLE, ctypes.POINTER(INPUT_RECORD), w.DWORD, ctypes.POINTER(w.DWORD)]
    for vk, char in ((0x28, chr(0)), (0x26, chr(0)), (0x51, "q")):
        time.sleep(1)
        r = INPUT_RECORD()
        r.EventType = 1
        e = r.Event.KeyEvent
        e.KeyDown, e.RepeatCount, e.VirtualKeyCode, e.uChar.UnicodeChar = 1, 1, vk, char
        k.WriteConsoleInputW(k.GetStdHandle(STD_INPUT_HANDLE), ctypes.byref(r), 1, ctypes.byref(w.DWORD()))
def screen(*a, **kw):
    app = opened(*a, **kw)
    def look(app):
        s = app.renderer.last_rendered_screen
        if s is None:  # quitting: the screen is put back
            return
        text = "".join(c.char for row in s.data_buffer.values() for c in row.values())
        drawn.append("samvada voices pick" in text and "quit" in text)
    app.after_render += look
    if sys.platform == "win32":  # only now: two threads importing the library at once can fail
        threading.Thread(target=press, daemon=True).start()
    return app
pick._screen = screen
if sys.platform == "win32":
    code = cli.main(["voices", "pick"])
else:
    import os
    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.input import create_pipe_input
    from prompt_toolkit.output import DummyOutput
    from samvada import engines, paths
    voices = engines.load_voices()
    lists = {l: pick.candidates(l, v, paths.voices_dirs()) for l, v in voices.items()}
    with create_pipe_input() as keys, create_app_session(input=keys, output=DummyOutput()):
        keys.send_text(chr(27) + "[B" + chr(27) + "[A" + "q")
        code = pick._tui(voices, list(voices), lists, os.environ)
sys.exit(code or (0 if drawn and all(drawn) else 3))
"""

TEST_TEXT = {"en": "Samvada speaks offline.", "zh": "Samvada 离线说话。",
             "ja": "サンヴァーダはオフラインで話します。", "fr": "Samvada parle hors ligne."}


def arch() -> str:
    """What this Python was built for (sysconfig: win-arm64, linux-aarch64, macosx-14.0-arm64);
    platform.machine() on Windows answers for the OS, even inside an emulated x64 Python. A
    macOS universal2 build holds both: there platform.machine() is the running process's."""
    tag = sysconfig.get_platform().rsplit("-", 1)[-1].lower()
    if tag == "universal2":
        tag = platform.machine().lower()
    return {"amd64": "x86_64", "x86_64": "x86_64", "aarch64": "arm64", "arm64": "arm64"}[tag]


def plat() -> str:
    os_name = {"linux": "linux", "darwin": "macos", "win32": "windows"}[sys.platform]
    return f"{os_name}-{arch()}"


def python_request() -> str:
    """The standalone CPython to put in the bundle: the same system and arch as this Python
    (on Windows uv would otherwise pick by the OS, and an ARM machine can run both)."""
    if WINDOWS:
        return f"cpython-{PYTHON}-windows-{'aarch64' if arch() == 'arm64' else 'x86_64'}-none"
    return PYTHON


def run(cmd: list, **kw) -> subprocess.CompletedProcess:
    print("+ " + " ".join(str(c) for c in cmd), flush=True)
    return subprocess.run([str(c) for c in cmd], check=True, **kw)


def git_commit() -> str:
    r = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    dirty = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--", "."],
                           capture_output=True, text=True, encoding="utf-8", errors="replace").stdout.strip()
    return (r.stdout.strip() or "unknown") + ("+dirty" if dirty else "")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def du(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file() and not p.is_symlink())


def python_exe(root: Path) -> Path:
    return root / "python.exe" if WINDOWS else root / "bin" / "python3"


def launcher_of(folder: Path) -> Path:
    return folder / "bin" / ("samvada.cmd" if WINDOWS else "samvada")


def kokoro_packs(langs: list[str]) -> list[str]:
    """The Kokoro packs the languages need: fr speaks through the en model (ff_siwis)."""
    want = {"en": "en", "zh": "zh", "fr": "en"}
    return sorted({f"{want[l]}-kokoro" for l in langs if l in want})


def voices_md(langs: list[str]) -> str:
    lock = tomllib.loads((ROOT / "src/samvada/voices.lock").read_text(encoding="utf-8"))
    lines = ["# Voices in this bundle", "",
             "Every file is pinned: a commit on the Hugging Face Hub (or a URL at a commit) and its",
             "sha256 (`samvada voices verify` checks them). Each voice keeps its own license: see its",
             "model card at the source before you redistribute it.", "",
             "| Pack | File | Source |", "|---|---|---|"]
    for f in lock["file"]:
        if f["pack"] in langs:
            src = (f"`{f['repo']}` @ `{f['revision'][:12]}`: `{f['path']}`" if f.get("repo")
                   else f"`{f['url']}`")
            lines.append(f"| {f['pack']} | `{f['dest']}` | {src} |")
    voices = tomllib.loads((ROOT / "src/samvada/voices.toml").read_text(encoding="utf-8"))
    lines += ["", "## Each voice's terms", ""]
    for lang in langs:
        base, _, kind = lang.partition("-")
        v = voices.get(base, {})
        v = v.get("fallback", {}) if kind == "kokoro" else v
        lines.append(f"- {lang}: {v.get('license', 'see its model card')}"
                     + (f" ({v['license_url']})" if v.get("license_url") else "")
                     + (f". Credit required: **{v['credit']}**" if v.get("credit") else ""))
    return "\n".join(lines) + "\n"


def verify(launcher: Path, names: list[str], env: dict) -> bool:
    """`voices verify` says "not installed; not verified" and exits 0 for a pack that is not
    there: every named pack must say "verified"."""
    r = subprocess.run([str(launcher), "voices", "verify", *names], env=env, capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    print(r.stdout + r.stderr, end="")
    said = {l.split(":", 1)[0]: l.split(":", 1)[1].strip() for l in r.stdout.splitlines() if ":" in l}
    bad = [n for n in names if not said.get(n, "").startswith("verified")]
    if bad:
        print(f"bundle: not verified: {' '.join(bad)}")
    return r.returncode == 0 and not bad


def build(version: str, langs: list[str], out: Path, work: Path, cache: Path,
          wheelhouse: Path | None = None, kokoro: bool = True) -> Path:
    name = f"samvada-{version}-{plat()}"
    archive = out / (f"{name}.zip" if WINDOWS else f"{name}.tar.gz")
    if archive.exists() or (out / name).exists():
        sys.exit(f"bundle: {archive} exists; a version is never overwritten (pick the next one)")
    stage = work / name
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)
    t0 = time.time()

    wheels = work / "wheel"
    shutil.rmtree(wheels, ignore_errors=True)
    run(["uv", "build", "--wheel", "--out-dir", wheels, ROOT])
    wheel = next(wheels.glob("samvada-*.whl"))

    pys = work / "python"
    run(["uv", "python", "install", "--install-dir", pys, python_request()])
    src = sorted(p for p in pys.glob(f"cpython-{PYTHON}.*") if p.is_dir() and not p.is_symlink())[-1]
    shutil.copytree(src, stage / "python", symlinks=True)
    py = python_exe(stage / "python")

    # Samvada's own dependencies at the versions and hashes of uv.lock, then Samvada
    needs = work / "requirements.txt"
    run(["uv", "export", "--quiet", "--project", ROOT, "--frozen", "--no-dev", "--no-emit-project",
         "--output-file", needs])
    run(["uv", "pip", "install", "--quiet", "--python", py, "--target", stage / "lib",
         "--require-hashes", "-r", needs])
    run(["uv", "pip", "install", "--quiet", "--python", py, "--target", stage / "lib",
         "--no-deps", wheel])
    (stage / "bin").mkdir()
    # lib/ on this Python's own path, relative, so the bundle can still be moved
    purelib = Path(subprocess.run([py, "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
                                  capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  check=True).stdout.strip())
    purelib.mkdir(parents=True, exist_ok=True)
    (purelib / "samvada-bundle.pth").write_text(
        Path(os.path.relpath(stage / "lib", purelib)).as_posix() + "\n", encoding="utf-8")
    launcher = launcher_of(stage)
    if WINDOWS:
        launcher.write_text(LAUNCHER_CMD.replace("\n", "\r\n"), newline="", encoding="utf-8")
        (stage / "bin" / "samvada").write_text(LAUNCHER_SH_WINDOWS, newline="\n", encoding="utf-8")
    else:
        launcher.write_text(LAUNCHER_SH, encoding="utf-8")
        launcher.chmod(0o755)

    env = {**os.environ, "SAMVADA_DOWNLOAD_CACHE": str(cache),
           "XDG_STATE_HOME": str(work / "state"), "XDG_DATA_HOME": str(work / "data")}
    built = {}
    if wheelhouse:  # wheels compiled for this system, found before the index
        env["UV_FIND_LINKS"] = str(wheelhouse.resolve())
        built = {w.name: sha256(w) for w in sorted(wheelhouse.glob("*.whl"))}
        print(f"bundle: wheelhouse {wheelhouse}: {', '.join(built) or 'empty'}")
    run([launcher, "voices", "add", *langs, "--piper", "--engine", "always"], env=env)
    kpacks = kokoro_packs(langs) if kokoro else []
    if kpacks:
        run([launcher, "voices", "add", *[k.split("-")[0] for k in kpacks], "--kokoro",
             "--engine", "always"], env=env)
    if not verify(launcher, langs + kpacks, env):
        sys.exit("bundle: the voices do not verify")
    shutil.rmtree(work / "state", ignore_errors=True)  # never ship a builder's state

    (stage / "VOICES.md").write_text(voices_md(langs + kpacks), encoding="utf-8")
    info = {
        "name": name, "version": version, "platform": plat(), "languages": langs,
        "packs": langs + kpacks, "engines": sorted(p.name for p in (stage / "engines").iterdir()
                                                    if p.is_dir() and not p.name.startswith(".")),
        # the profile it starts on (paths.bundle_profile); balanced = the package's own voices
        "profile": "kokoro" if kpacks else "balanced",
        "python": src.name, "source_commit": git_commit(), "compiled_wheels": built,
        "voices_lock_sha256": sha256(ROOT / "src/samvada/voices.lock"),
        "built": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "size_bytes": du(stage),
    }
    (stage / "BUNDLE.json").write_text(json.dumps(info, indent=1, ensure_ascii=False) + "\n",
                                       encoding="utf-8")

    out.mkdir(parents=True, exist_ok=True)
    tmp = archive.with_name(archive.name + ".part")
    if WINDOWS:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for p in sorted(stage.rglob("*")):
                z.write(p, Path(name) / p.relative_to(stage))
    else:
        with tarfile.open(tmp, "w:gz", compresslevel=6) as tar:
            tar.add(stage, arcname=name)
    tmp.replace(archive)
    # LF on every system: macOS shasum reads a CR into the file name ("No such file")
    (out / f"{archive.name}.sha256").write_text(f"{sha256(archive)}  {archive.name}\n", encoding="utf-8",
                                                newline="\n")
    print(f"bundle: {archive} ({archive.stat().st_size / 1e6:.0f} MB packed, "
          f"{info['size_bytes'] / 1e6:.0f} MB unpacked) in {time.time() - t0:.0f}s")
    return archive


def wav_seconds(path: Path) -> tuple[float, int]:
    with wave.open(str(path)) as w:
        return w.getnframes() / w.getframerate(), w.getframerate()


KOKORO_RATE = 24000  # Kokoro writes 24 kHz; every Piper voice of the bundle 22.05 kHz or less
KOKORO_LANGS = ("en", "zh", "fr")  # what the profile `kokoro` gives to Kokoro


def unpack(archive: Path, where: Path) -> Path:
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as z:
            z.extractall(where)
    else:
        with tarfile.open(archive) as tar:
            tar.extractall(where, filter="tar")
    return next(p for p in where.iterdir() if p.is_dir())


def check_clips(out: Path, langs: list[str], ok: bool, kokoro: bool = False) -> bool:
    """Every language spoke more than half a second, and by the family expected: Kokoro for
    en, zh and fr when `kokoro`, else Piper (told apart by the sample rate)."""
    for i, lang in enumerate(langs, 1):
        clip = out / f"{i}-{lang}.wav"
        if clip.is_file():
            secs, rate = wav_seconds(clip)
            family = "kokoro" if rate == KOKORO_RATE else "piper"
            want = "kokoro" if kokoro and lang in KOKORO_LANGS else "piper"
            print(f"bundle test: {out.name}: {lang}: {clip.name} {secs:.2f}s of audio, {rate} Hz"
                  f" ({family}{'' if family == want else ', expected ' + want})")
            ok &= secs > 0.5 and family == want
        else:
            print(f"bundle test: {out.name}: {lang}: no clip")
            ok = False
    return ok


def verdict(ok: bool, out: Path) -> int:
    print(f"bundle test: {'PASSED' if ok else 'FAILED'} (clips in {out})")
    return 0 if ok else 1


def git_bash() -> Path | None:
    """Git for Windows' bash (where Claude Code runs commands); never System32's, which is WSL."""
    bash = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "bin" / "bash.exe"
    return bash if WINDOWS and bash.is_file() else None


def agent_paths(folder: Path, langs: list[str], env: dict) -> subprocess.CompletedProcess:
    """The ways an agent reaches the bundle: its hooks run the bundle's python with no launcher
    (so nothing sets PYTHONPATH or the folders), and on Windows its commands run in Git Bash,
    which must find `samvada` by name."""
    r = subprocess.run([str(python_exe(folder / "python")), "-s", "-m", "samvada", "voices",
                        "verify", *langs], env=env)
    print(f"bundle test: python -m samvada, no launcher: exit {r.returncode}")
    bash = git_bash()
    if r.returncode == 0 and bash:
        r = subprocess.run([str(bash), "-c", 'PATH="$(cygpath -u "$1"):$PATH"; shift; '
                            'samvada voices verify "$@"', "sh", str(folder / "bin"), *langs], env=env)
        print(f"bundle test: samvada by name in Git Bash: exit {r.returncode}")
    if r.returncode == 0:  # setup's plan reads the real PATH (Windows: the registry), changes nothing
        home = Path(env["HOME"])
        r = subprocess.run([str(launcher_of(folder)), "setup", "--dry-run", "--no-call"],
                           env={**env, "CLAUDE_CONFIG_DIR": str(home / ".claude"),
                                "XDG_CONFIG_HOME": str(home / "config"), "XDG_BIN_HOME": str(home / "bin")},
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        plan = [l for l in r.stdout.splitlines() if l.strip().startswith("path")]
        print(f"bundle test: setup --dry-run: exit {r.returncode}; " + (" | ".join(plan) or "no path step"))
        if r.returncode == 0 and not plan:
            r = subprocess.CompletedProcess(r.args, 1)
    return r


def test(archive: Path, langs: list[str], work: Path, local: bool) -> int:
    where = work / f"test-{time.strftime('%Y%m%d-%H%M%S')}"
    where.mkdir(parents=True)
    folder = unpack(archive, where)
    info = json.loads((folder / "BUNDLE.json").read_text(encoding="utf-8"))
    kokoro = info.get("profile") == "kokoro"  # two families: speak on each profile
    out = where / "out"
    runs = ["default"] + (["balanced"] if kokoro else [])
    for r in runs:
        (out / r).mkdir(parents=True)
    names = info.get("packs", langs)
    pairs = [x for l in langs for x in (l, TEST_TEXT[l])]
    if not local:
        engine = shutil.which("podman") or shutil.which("docker")
        if not engine:
            sys.exit("bundle test: needs podman or docker (or use --local)")
        if folder.joinpath("bin", "samvada").exists():
            folder.joinpath("bin", "samvada").chmod(0o755)
        # every pack must say "verified" (verify passes a pack that is not there)
        check = " ".join(f'grep -q "^{n}: verified" /tmp/v || exit 8;' for n in names)
        speak = " && ".join(("" if r == "default" else f"SAMVADA_PROFILE={r} ")
                            + f'/opt/samvada/bin/samvada speak --save /out/{r} "$@"' for r in runs)
        cmd = [engine, "run", "--rm", "--network", "none",
               "-v", f"{folder}:/opt/samvada:ro,Z", "-v", f"{out}:/out:Z",
               "-e", "HOME=/tmp", "-e", f"PICKER={PICKER_CHECK}", "debian:testing",
               "sh", "-c", 'command -v python3 && echo "python3 found: not a clean machine" && exit 9; '
                           f'/opt/samvada/bin/samvada voices verify {" ".join(names)} > /tmp/v; cat /tmp/v; {check} '
                           # an agent's hook: the bundle's python, no launcher, no folders set
                           '/opt/samvada/python/bin/python3 -s -m samvada voices verify && '
                           '/opt/samvada/bin/samvada profile && '
                           '/opt/samvada/python/bin/python3 -s -c "$PICKER" && '
                           'echo "bundle test: voices pick, full screen, keys down up q: exit 0" && ' + speak, "sh", *pairs]
        t0 = time.perf_counter()
        r = subprocess.run(cmd)
        print(f"bundle test: container run took {time.perf_counter() - t0:.2f}s (verify and speak)")
        print(f"bundle test: container exit {r.returncode} (network none, no Python on the image)")
        ok = r.returncode == 0
        for run_ in runs:
            ok = check_clips(out / run_, langs, ok, kokoro and run_ == "default")
        return verdict(ok, out)
    # local: no container here; cut the network for this process tree as far as a user can
    home = where / "home"
    home.mkdir()
    closed = "http://127.0.0.1:9"
    env = {k: v for k, v in os.environ.items() if not k.upper().endswith("_PROXY")}
    env |= {"HTTP_PROXY": closed, "HTTPS_PROXY": closed, "ALL_PROXY": closed, "NO_PROXY": "",
            "HF_HUB_OFFLINE": "1", "SAMVADA_ONLINE": "off", "HOME": str(home),
            "USERPROFILE": str(home), "XDG_STATE_HOME": str(home / "state"),
            "XDG_DATA_HOME": str(home / "data"), "PYTHONPATH": ""}
    launcher = launcher_of(folder)
    seen = subprocess.run([str(python_exe(folder / "python")), "-c",
                           "import platform, sys, sysconfig; print(f'built for {sysconfig.get_platform()}, '"
                           "f'on a {platform.machine()} OS, Python {sys.version.split()[0]}')"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace").stdout.strip()
    # platform.machine() is the OS's (Windows asks WMI); sysconfig is what python.exe was built for
    print(f"bundle test: the bundle's Python: {seen}")
    ok = verify(launcher, names, env)
    r1 = agent_paths(folder, langs, env) if ok else subprocess.CompletedProcess([], 1)
    ok &= r1.returncode == 0
    try:  # the picker's full screen, on Windows in a real console
        code = subprocess.run([str(python_exe(folder / "python")), "-s", "-c", PICKER_CHECK], timeout=60, env=env,
                              creationflags=subprocess.CREATE_NEW_CONSOLE if WINDOWS else 0).returncode
    except subprocess.TimeoutExpired:
        code = "none in 60 s"
    print(f"bundle test: voices pick, full screen, keys down up q: exit {code}")
    ok &= code == 0
    for run_ in runs:
        t0 = time.perf_counter()
        r2 = subprocess.run([str(launcher), "speak", "--save", str(out / run_), *pairs],
                            env=env | ({} if run_ == "default" else {"SAMVADA_PROFILE": run_}))
        took = time.perf_counter() - t0
        print(f"bundle test: {run_}: local exit {r2.returncode} (proxies closed, Hub offline)")
        # wall clock of the whole speak call: start-up, model load and synthesis, every language
        print(f"bundle test: {run_}: speak took {took:.2f}s for {len(langs)} languages")
        ok = check_clips(out / run_, langs, ok and r2.returncode == 0, kokoro and run_ == "default")
    return verdict(ok, out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("version", nargs="?")
    ap.add_argument("--langs", default="en,zh,ja,fr", help="the packs inside (default: all four)")
    ap.add_argument("--out", type=Path, default=SCRATCH / "bundles")
    ap.add_argument("--work", type=Path, default=SCRATCH / "work")
    ap.add_argument("--cache", type=Path, default=SCRATCH / "download-cache")
    ap.add_argument("--wheelhouse", type=Path, help="wheels compiled for this system (Windows arm64)")
    ap.add_argument("--no-kokoro", action="store_true", help="Piper only: no Kokoro engine or models")
    ap.add_argument("--test", action="store_true", help="also test in a container with no network")
    ap.add_argument("--test-local", action="store_true", help="also test here, network cut by proxy")
    ap.add_argument("--test-only", type=Path, metavar="ARCHIVE", help="only test this archive")
    ap.add_argument("--local", action="store_true", help="with --test-only: test here, not in a container")
    a = ap.parse_args()
    langs = [l for l in a.langs.split(",") if l]
    if a.test_only:
        return test(a.test_only, langs, a.work, a.local)
    if not a.version:
        ap.error("a version is needed to build")
    archive = build(a.version, langs, a.out, a.work, a.cache, a.wheelhouse, kokoro=not a.no_kokoro)
    if a.test or a.test_local:
        return test(archive, langs, a.work, local=a.test_local)
    return 0


if __name__ == "__main__":
    sys.exit(main())
