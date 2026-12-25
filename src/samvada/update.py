"""Samvada's own updates: look for a newer release, and install it when the owner says yes.

- **Look.** One plain read of PyPI's public page of this package, and, when it names a newer release, of that
  release's CHANGES.md on GitHub. Nothing about this machine is sent; the two places see an internet address, as with
  any web page. By itself only after `samvada update --auto-check on` (off by default), at most once a day, and only
  from a command typed at a terminal: never in a pipe, a script, an agent's call or CI. While the switch is off only
  `samvada update` contacts anybody.
- **The update** is done by a program of its own (this file, copied, run by the Python underneath, because Samvada's
  own files are replaced on the way). In this order, and any failure stops it there:
    1. the wheel is downloaded (cut off, it goes on where it stopped) and has the SHA-256 PyPI gives;
    2. PyPI's attestation (Sigstore) proves that this very file was built by OUR repository's release workflow (REPO
       and WORKFLOW below are written here, never taken from the answer). The check is PyPA's own tool, at a fixed
       version, with the packages it needs as they were on a fixed day;
    3. uv installs the release into a folder of the work's own, a trial: that fetches every package it needs, and what
       it wrote must be byte for byte the checked wheel's. On a slow line 1 to 3 take long; Samvada works on meanwhile;
    4. the program as it is now is copied aside: the way back needs no network;
    5. uv installs the release in the program's place, offline, from what the trial fetched: about a second; the files
       are compared again;
    6. the new `samvada` must start and say its version. If anything from 5 on fails, the copy goes back in place.
- **What it is not:** the check proves who built the file, not that the code is good, and it covers this package, not
  the packages it depends on (uv checks those against PyPI's hashes, as always). Voices and engines are not touched.
- **Installed another way** (pip, pipx, the standalone bundle, a source folder, uv with options of one's own), and on
  Windows, where a running program's files can't be replaced: nothing is touched; it says what to run.

This file also runs alone (`python -I update.py <spec.json>`): only the standard library at the top; Samvada's other
modules are imported inside the functions of the command.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.error
import urllib.request
import zipfile
from collections.abc import Mapping
from pathlib import Path

PACKAGE, WHEEL = "samvada", "samvada"
REPO, WORKFLOW = "congzhangzh/samvada", "release.yml"
INDEX = f"https://pypi.org/pypi/{PACKAGE}/json"
PROVENANCE = f"https://pypi.org/integrity/{PACKAGE}/{{version}}/{{file}}/provenance"
NOTES = f"https://raw.githubusercontent.com/{REPO}/v{{version}}/src/samvada/CHANGES.md"
RELEASES = f"https://github.com/{REPO}/releases"
FILES = "https://files.pythonhosted.org/"
# The attestation check: PyPA's tool at a fixed version, its dependencies as of a fixed day, on a fixed Python
CHECKER = ["--python", "3.14", "--exclude-newer", "2026-12-24T00:00:00Z", "pypi-attestations==0.0.32"]

VERSION = re.compile(r"(\d{8})\.(\d{1,4})\Z")  # a release, never an rc
DAY = 86400
FETCHING = 7200   # seconds a download may take: a line of 6 KB/s was seen (2026-12-24), 20 min for our file alone
SILENT = 60       # and this long without a byte is a cut line: it is asked again, from where it stopped
AGAIN = 6         # times in a row without anything new, then it gives up
SLOW_LINE = {"UV_HTTP_TIMEOUT": str(SILENT), "UV_HTTP_RETRIES": "10"}  # the same for uv's own downloads
PASS_ENV = ("PATH", "HOME", "LANG", "XDG_RUNTIME_DIR", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME",
            "XDG_STATE_HOME", "UV_CACHE_DIR", "UV_PYTHON_INSTALL_DIR", "SSL_CERT_FILE", "SSL_CERT_DIR", "TMPDIR",
            "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "all_proxy", "no_proxy")
SAY = {
    "net": "PyPI can't be reached now: {why}",
    "odd": "PyPI's answer is not a release Samvada knows how to read",
    "sum": "the downloaded file is not the one PyPI names (its SHA-256 differs)",
    "sign": "its signature does not prove that Samvada's own release workflow built it: {why}",
    "differs": "what was installed is not the checked file ({why}); if a newer release just came out, try again",
    "uv": "uv could not install it: {why}",
    "no_start": "the new version does not start: {why}",
    "failed": "the update failed: {why}",
    "slow": "the download took more than two hours, so it was stopped",
    "stopped": "stopped, as you asked; nothing was changed",
    "busy": "another update is running",
    "no_uv": "uv is not found. Run: {command}",
    "no_back": "there is no earlier version to go back to here",
    "how.source": "Samvada runs from a source folder here, which is never overwritten. There: {command}",
    "how.bundle": "this is the standalone bundle: take the new one from {command}",
    "how.windows": "on Windows a running program can't replace itself. Run: {command}",
    "how.uv-own": "Samvada was installed by uv with options of your own, which are left alone. Run: {command}",
    "how.pipx": "Samvada was installed by pipx. Run: {command}",
    "how.pip": "Samvada was installed by pip. Run: {command}",
}


class Refused(Exception):
    """Why it was not done. `key` is its sentence in SAY."""

    def __init__(self, key: str, **kw):
        self.key, self.kw = key, kw
        super().__init__(SAY[key].format(**{"why": "", "command": ""} | kw))


def order(v: str) -> tuple[int, int] | None:
    m = VERSION.match(v or "")
    return (int(m[1]), int(m[2])) if m else None


# ---- reading the public pages -----------------------------------------------------------------------------------------

class _SameHost(urllib.request.HTTPRedirectHandler):
    """A redirect may only stay on https and on the host that was asked."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        from urllib.parse import urlsplit
        a, b = urlsplit(req.full_url), urlsplit(newurl)
        if b.scheme != "https" or b.hostname != a.hostname:
            raise Refused("net", why=f"{a.hostname} sent it elsewhere")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _more(url: str, body: bytearray, most: int, timeout: float) -> None:
    """Read the page into `body`, on from what it holds. What came before a line broke stays in it."""
    from http.client import HTTPException
    had = {"Range": f"bytes={len(body)}-"} if body else {}
    req = urllib.request.Request(url, headers={"User-Agent": PACKAGE, "Accept": "*/*"} | had)
    try:
        with urllib.request.build_opener(_SameHost).open(req, timeout=timeout) as r:
            if body and r.status != 206:  # it sends the whole file again
                body.clear()
            told, start = r.headers.get("Content-Length") or "", len(body)
            while len(body) <= most and (chunk := r.read1(65536)):
                body += chunk
    except HTTPException as e:
        raise OSError(str(e) or type(e).__name__) from None
    if len(body) > most or (told.isdigit() and int(told) != len(body) - start):
        raise OSError("too long, or cut short")


def fetch(url: str, most: int, timeout: float = 15, patient: bool = False, sleep=time.sleep) -> bytes:
    """GET one public https page, at most `most` bytes. No cookie, no account, nothing that names this machine.
    patient: a big file on a slow or broken line: asked again from where it stopped, as long as more of it comes."""
    if not url.startswith("https://"):
        raise Refused("net", why="not https")
    body, nothing, end = bytearray(), 0, time.monotonic() + FETCHING
    while True:
        had = len(body)
        try:
            _more(url, body, most, timeout)
            return bytes(body)
        except (OSError, ValueError) as e:  # URLError, a timeout, TLS: all OSError
            nothing = 0 if len(body) > had else nothing + 1
            no = isinstance(e, urllib.error.HTTPError) and e.code < 500  # an answer, not a broken line
            if not patient or no or len(body) > most or nothing >= AGAIN or time.monotonic() > end:
                raise Refused("net", why=str(getattr(e, "reason", "") or e)[:200]) from None
            sleep(min(2 ** nothing, 30))


def newest(get=fetch) -> dict:
    """The newest release on PyPI: {version, file, url, sha256}, each part checked for its form."""
    try:
        d = json.loads(get(INDEX, 8_000_000))
        v = d["info"]["version"]
        name = f"{WHEEL}-{v}-py3-none-any.whl"
        u = next(x for x in d["urls"] if x["filename"] == name)
        out = {"version": v, "file": name, "url": u["url"], "sha256": u["digests"]["sha256"]}
        good = (order(v) and not d["info"].get("yanked") and not u.get("yanked") and out["url"].startswith(FILES)
                and out["url"].endswith("/" + name) and re.fullmatch(r"[0-9a-f]{64}", out["sha256"]))
    except Refused:
        raise
    except (ValueError, KeyError, TypeError, StopIteration):
        good = None
    if not good:
        raise Refused("odd")
    return out


def headlines(md: str, have: str, new: str, most: int = 6) -> list[str]:
    """What is new in the releases after `have` up to `new`: the bold start of each point, as plain text."""
    out = []
    for part in re.split(r"(?m)^## ", md)[1:]:
        v = part.partition("\n")[0].strip()
        if order(v) and (order(have) or (0, 0)) < order(v) <= order(new):
            out += [re.sub(r"[`*]", "", " ".join(m.split()))[:160] for m in re.findall(r"(?ms)^- \*\*(.+?)\*\*", part)]
    return out[:most]


# ---- how Samvada is installed ----------------------------------------------------------------------------------------

def _receipt(prefix: Path) -> dict:
    try:
        return tomllib.loads((prefix / "uv-receipt.toml").read_text(encoding="utf-8")).get("tool", {})
    except (OSError, ValueError):
        return {}


def installed(prefix: Path | None = None) -> dict:
    """{kind, command, ...}. kind "uv" is the one `samvada update` replaces; for any other, `command` is what to run."""
    from . import __version__, paths
    prefix = Path(prefix or sys.prefix)
    if paths.bundle_root():
        return {"kind": "bundle", "command": RELEASES}
    if not order(__version__):  # only a release stamps its version
        return {"kind": "source", "command": "git pull --ff-only"}
    tool = _receipt(prefix)
    if tool:
        reqs = tool.get("requirements") or []
        plain = (len(reqs) == 1 and reqs[0].get("name") == PACKAGE and not set(reqs[0]) - {"name", "specifier", "extras"}
                 and not tool.get("constraints") and not tool.get("overrides") and not tool.get("options"))
        bins = {str(Path(e["install-path"]).parent) for e in tool.get("entrypoints", []) if e.get("install-path")}
        if not plain or len(bins) != 1:  # from a file or a git, with other packages beside it: theirs to run
            return {"kind": "uv-own", "command": f"uv tool upgrade {PACKAGE}"}
        python = str(tool.get("python") or f"{sys.version_info[0]}.{sys.version_info[1]}")
        extras = [str(x) for x in reqs[0].get("extras") or []]
        what = PACKAGE + (f"[{','.join(extras)}]" if extras else "")
        if sys.platform == "win32":
            return {"kind": "windows", "command": f'uv tool install --python {python} "{what}>={{version}}"'}
        return {"kind": "uv", "command": f"uv tool upgrade {PACKAGE}", "prefix": str(prefix), "bin": bins.pop(),
                "python": python, "what": what}
    if "pipx" in prefix.parts:
        return {"kind": "pipx", "command": f"pipx upgrade {PACKAGE}"}
    return {"kind": "pip", "command": f"{Path(sys.executable).name} -m pip install -U {PACKAGE}"}


# ---- what it remembers: <state>/update/ --------------------------------------------------------------------------------

def folder(state: Path) -> Path:
    d = state / "update"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d


def _json(p: Path) -> dict:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(p: Path, d: dict) -> None:
    tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    tmp.replace(p)


def memory(state: Path) -> dict:
    return _json(state / "update" / "memory.json")


def remember(state: Path, **kw) -> dict:
    d = memory(state) | kw
    _write(folder(state) / "memory.json", d)
    return d


def look(state: Path, get=None, now: float | None = None) -> dict | None:
    """Look once. The newer release ({version, notes, ...}), or None when this one is the newest."""
    from . import __version__ as have
    get = get or fetch
    new = newest(get)
    if order(have) and order(new["version"]) <= order(have):
        remember(state, looked=now or time.time(), found=None)
        return None
    new["notes"] = []
    if order(have):  # a source folder has its own log
        try:
            new["notes"] = headlines(get(NOTES.format(version=new["version"]), 2_000_000).decode("utf-8", "replace"),
                                     have, new["version"])
        except Refused:  # the notes are a courtesy: the release page is named
            pass
    remember(state, looked=now or time.time(), found=new)
    return new


def waiting(state: Path) -> str:
    """The newer version a look found, for `samvada status` and the line after a command: only with the switch on."""
    from . import __version__ as have
    m = memory(state)
    f = m.get("found")
    ok = m.get("auto") is True and isinstance(f, dict) and order(have) and order(str(f.get("version", "")))
    return f["version"] if ok and order(f["version"]) > order(have) else ""


def after(state: Path, env: Mapping[str, str] = os.environ, spawn=subprocess.Popen, now: float | None = None) -> None:
    """After a command, with the switch on: one line when a newer release is known, and once a day a look beside it that
    nothing waits for. Only at a terminal: never in a pipe, a script, an agent's call or CI."""
    m = memory(state)
    if m.get("auto") is not True or env.get("CI") or not (sys.stdout.isatty() and sys.stderr.isatty() and sys.stdin.isatty()):
        return
    if v := waiting(state):
        print(f"samvada: {v} is out; to install it: samvada update", file=sys.stderr)
    if not 0 <= (now or time.time()) - float(m.get("looked") or 0) < DAY:
        remember(state, looked=now or time.time())  # now, so that two commands start one look
        spawn([sys.executable, "-m", "samvada", "update", "--look"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
              stderr=subprocess.DEVNULL, start_new_session=True)


def back_to(state: Path, here: dict) -> str:
    """The version one step back, when its copy is here."""
    from . import __version__ as have
    b = _json(state / "update" / "back.json")
    v = str(b.get("version", ""))
    ok = here["kind"] == "uv" and b.get("prefix") == here["prefix"] and (state / "update" / "back" / "bin").is_dir()
    return v if ok and order(v) and v != have else ""


# ---- samvada update --------------------------------------------------------------------------------------------------

UPDATE_USAGE = """\
usage: samvada update [--check | --back] [--yes]
       samvada update --auto-check on|off

update        look on PyPI; when there is a newer release: show what is new, ask once, install it
--check       only look (exit 10: there is a newer one)
--back        one step back, to the version from before the last update; no network
--yes         don't ask
--auto-check  off by default. on: a command typed at a terminal looks once a day, in the background, and says it in
              one line; `samvada status` shows it too. It never installs by itself
"""


def _base_python() -> str:
    """The Python under the tool's environment: it stays while the environment is replaced."""
    return os.path.realpath(getattr(sys, "_base_executable", "") or sys.executable)


def _to_its_end(cmd: list[str], env: dict) -> int:
    """Run the work and wait. Ctrl+C here must not end it half way (subprocess.run would kill it): the work itself
    hears Ctrl+C, stops while nothing is changed, and ignores it after that; this only goes on waiting."""
    sys.stdout.flush()  # in a pipe too, what was said before comes first
    p = subprocess.Popen(cmd, env=env)
    while True:
        try:
            return p.wait()
        except KeyboardInterrupt:
            continue


def command(args: list[str], state: Path, run=_to_its_end, env: Mapping[str, str] = os.environ) -> int:
    """Exit 0 done or nothing to do, 1 not done, 2 can't be done this way or bad usage, 10 (--check) a newer release."""
    from . import __version__ as have
    if args in (["-h"], ["--help"]):
        print(UPDATE_USAGE)
        return 0
    if args == ["--look"]:  # the background look (after()): silent, whatever happens
        try:
            look(state)
        except Refused:
            pass
        return 0
    if args[:1] == ["--auto-check"] and len(args) == 2 and args[1] in ("on", "off"):
        remember(state, auto=args[1] == "on")
        print("Samvada now looks for a newer release once a day, after a command at a terminal. It never installs one "
              "by itself." if args[1] == "on" else "the automatic look is off: nobody is asked until you do")
        return 0
    if set(args) - {"--check", "--back", "--yes"} or {"--check", "--back"} <= set(args) or len(args) != len(set(args)):
        print(UPDATE_USAGE, file=sys.stderr)
        return 2
    here, back = installed(), "--back" in args
    try:
        if back:
            want = back_to(state, here)
            if not want:
                raise Refused("no_back")
            new = {"version": want}
            print(f"installed: {have}; back to: {want}")
        else:
            new = look(state)
            from . import source
            print(f"installed: {source.describe()}")
            if not new:
                print("this is the newest release")
                return 0
            print(f"{'newest release' if here['kind'] == 'source' else 'newer'}: {new['version']}"
                  + "".join(f"\n  - {x}" for x in new["notes"]) + f"\n  {RELEASES}/tag/v{new['version']}")
            if here["kind"] == "source" and source.holds(new["version"]):
                print("the source folder holds that release already: nothing to update")
                return 0
            if "--check" in args:
                return 10 if order(have) else 0
        if here["kind"] != "uv":
            raise Refused(f"how.{here['kind']}", command=here["command"].replace("{version}", new["version"]))
        uv = shutil.which("uv") or next((str(p) for p in (Path.home() / ".local/bin/uv", Path.home() / ".cargo/bin/uv")
                                         if p.is_file()), "")
        if not uv and not back:
            raise Refused("no_uv", command=here["command"])
        print("A sentence being spoken now may be cut off; the voices and your settings stay as they are.")
        if "--yes" not in args:
            if not sys.stdin.isatty():
                print("samvada: no terminal to ask in: add --yes", file=sys.stderr)
                return 2
            if input("Go on? [y/N] ").strip().lower() not in ("y", "yes"):
                return 1
        spec = {"new": new, "have": have, "back": back, "uv": uv, "folder": str(folder(state)),
                **{k: here[k] for k in ("prefix", "bin", "python", "what")},
                "env": {k: env[k] for k in PASS_ENV if k in env} | {"PYTHONUTF8": "1"}}
    except Refused as e:
        print(f"samvada: {e}", file=sys.stderr)
        return 2
    d = folder(state)
    work_dir = Path(tempfile.mkdtemp(prefix="work-", dir=d))
    try:
        shutil.copyfile(Path(__file__), work_dir / "update.py")
        _write(work_dir / "spec.json", spec)
        return run([_base_python(), "-I", "-X", "utf8", str(work_dir / "update.py"), str(work_dir / "spec.json")],
                   spec["env"])
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


# ---- the work: a program of its own from here on (no other module of Samvada) --------------------------------------------

def check_file(wheel: Path, new: dict, spec: dict, get=fetch, run=subprocess.run) -> None:
    """The wheel is the one our release workflow built, or Refused."""
    data = wheel.read_bytes()
    if hashlib.sha256(data).hexdigest() != new["sha256"]:
        raise Refused("sum")
    raw = get(PROVENANCE.format(version=new["version"], file=new["file"]), 2_000_000)
    try:
        # every bundle must hold a signature: the tool below loops over them, and says OK to an empty list
        by = [(b["publisher"], b["attestations"]) for b in json.loads(raw)["attestation_bundles"]]
        ours = bool(by) and all(isinstance(a, list) and a and (p["kind"], p["repository"], p["workflow"]) ==
                                ("GitHub", REPO, WORKFLOW) for p, a in by)
    except (ValueError, KeyError, TypeError):
        ours = False
    if not ours:
        raise Refused("sign", why="not published by our release workflow")
    prov = wheel.with_name("provenance.json")
    prov.write_bytes(raw)
    r = run([spec["uv"], "tool", "run", "--no-config", *CHECKER, "verify", "pypi", "--repository",
             f"https://github.com/{REPO}", "--provenance-file", str(prov), str(wheel)],
            env=spec["env"] | SLOW_LINE, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=FETCHING, check=False)
    if r.returncode != 0:
        raise Refused("sign", why=((r.stderr or r.stdout).strip().splitlines() or ["no answer"])[-1][:200])


def same_files(wheel: Path, prefix: Path) -> None:
    """What uv installed is the checked wheel, byte for byte (its RECORD is uv's own to write)."""
    site = next(iter(sorted(prefix.glob("lib/python*/site-packages"))), None)
    if site is None:
        raise Refused("differs", why="no site-packages")
    with zipfile.ZipFile(wheel) as z:
        for n in z.namelist():
            if n.endswith("/") or n.endswith(".dist-info/RECORD"):
                continue
            f = site / n
            if not f.resolve().is_relative_to(site.resolve()) or not f.is_file() or f.read_bytes() != z.read(n):
                raise Refused("differs", why=n[:120])


def swap(prefix: Path, other: Path) -> None:
    """Put the copy `other` in the program's place; what was there moves to `other`. Undone if a step fails."""
    aside = prefix.with_name(f".{prefix.name}.aside")
    if aside.exists() and not prefix.exists():  # a swap that was cut off (a power cut): the only good one
        aside.rename(prefix)
    if aside.exists():
        shutil.rmtree(aside)
    if prefix.exists():
        prefix.rename(aside)
    try:
        shutil.move(str(other), str(prefix))
    except OSError:
        if prefix.exists():
            shutil.rmtree(prefix, ignore_errors=True)
        if aside.exists():
            aside.rename(prefix)
        raise
    if aside.exists():
        shutil.move(str(aside), str(other))


def relink(prefix: Path) -> None:
    """The program's commands (~/.local/bin/samvada) exist again: an install that failed may have removed them."""
    for e in _receipt(prefix).get("entrypoints", []):
        link, to = Path(e.get("install-path", "")), prefix / "bin" / str(e.get("name", ""))
        if link.name and to.is_file() and not link.exists():
            link.unlink(missing_ok=True)  # a link to nowhere
            link.symlink_to(to)


def starts(spec: dict, version: str, run=subprocess.run) -> None:
    """The installed command starts and is that version, or Refused."""
    r = run([str(Path(spec["prefix"]) / "bin" / PACKAGE), "version"], env=spec["env"], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60, check=False, stdin=subprocess.DEVNULL)
    if r.returncode or r.stdout.strip() != f"{PACKAGE} {version}":
        raise Refused("no_start", why=((r.stderr or r.stdout).strip().splitlines() or ["no answer"])[-1][:200])


def _install(spec: dict, wheel: Path, run=subprocess.run, trial: Path | None = None) -> None:
    """uv installs the release and its files are the checked wheel's. trial: into that folder, everything fetched;
    else in the program's place, offline: only what the trial left in uv's cache."""
    prefix = trial / "tools" / PACKAGE if trial else Path(spec["prefix"])
    env = spec["env"] | SLOW_LINE | {"UV_TOOL_DIR": str(prefix.parent), "UV_TOOL_BIN_DIR": str(trial / "bin") if trial else spec["bin"]}
    # >= and not ==: an exact version would pin the owner, and `uv tool upgrade` would never move again
    r = run([spec["uv"], "tool", "install", "--no-config", *(["--refresh-package", PACKAGE] if trial else ["--offline"]),
             "--python", spec["python"], f"{spec['what']}>={spec['new']['version']}"], env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=FETCHING if trial else 600, check=False)
    if r.returncode:
        raise Refused("uv", why=((r.stderr or r.stdout).strip().splitlines() or ["?"])[-1][:200])
    same_files(wheel, prefix)


def work(spec: dict, here: Path, get=fetch, run=subprocess.run, say=print, no_way_out=lambda: None) -> None:
    """The whole update (or the step back); Refused when it was not done: the old version is in its place then.
    no_way_out: called when the program is about to be replaced: from there on Ctrl+C is not heard."""
    base, prefix, new = Path(spec["folder"]), Path(spec["prefix"]), spec["new"]
    copy, back = base / "back", base / "back.json"
    was = {"version": spec["have"], "prefix": str(prefix)}
    if spec["back"]:
        no_way_out()
        swap(prefix, copy)
        relink(prefix)
        try:
            starts(spec, new["version"], run)
        except (Refused, OSError, subprocess.TimeoutExpired) as e:
            swap(prefix, copy)
            relink(prefix)
            raise e if isinstance(e, Refused) else Refused("no_start", why=str(e)[:200])
        return _write(back, was)
    try:
        say(f"downloading {new['file']}")
        wheel = here / new["file"]
        wheel.write_bytes(get(new["url"], 200_000_000, SILENT, True))
        say("checking its sum and its signature")
        check_file(wheel, new, spec, get, run)
        say("fetching the packages it needs (Ctrl+C stops it here; nothing is changed yet)")
        _install(spec, wheel, run, trial=here)
        no_way_out()
    except KeyboardInterrupt:
        raise Refused("stopped") from None
    except subprocess.TimeoutExpired:
        raise Refused("slow") from None
    back.unlink(missing_ok=True)  # first: a half made copy is never offered as a step back
    if copy.exists():
        shutil.rmtree(copy)
    shutil.copytree(prefix, copy, symlinks=True)
    _write(back, was)  # before anything is replaced: after a power cut in the middle the way back is known
    try:
        say(f"installing {new['version']}")
        _install(spec, wheel, run)
        starts(spec, new["version"], run)
    except Exception:  # whatever it was: the old version goes back
        swap(prefix, copy)
        relink(prefix)
        back.unlink(missing_ok=True)
        shutil.rmtree(copy, ignore_errors=True)  # the failed one: not a step anybody should go back to
        say("the version from before is back in place")
        raise


def main(argv: list[str]) -> int:
    import fcntl
    import signal
    signal.signal(signal.SIGHUP, signal.SIG_IGN)  # a closed terminal: it goes on to its end
    signal.signal(signal.SIGINT, signal.default_int_handler)  # Ctrl+C: only until the program is being replaced
    p = Path(argv[0])
    spec = json.loads(p.read_text(encoding="utf-8"))
    with open(Path(spec["folder"]) / "lock", "a", encoding="utf-8") as lock:
        try:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise Refused("busy") from None
            work(spec, p.parent, no_way_out=lambda: signal.signal(signal.SIGINT, signal.SIG_IGN))
        except Refused as e:
            print(f"samvada: {e}. {spec['have']} stays.", file=sys.stderr)
            return 1
        except (OSError, subprocess.TimeoutExpired, zipfile.BadZipFile) as e:
            print(f"samvada: {SAY['failed'].format(why=e)}", file=sys.stderr)
            return 1
    # warm engines of the version before run its code: they stop, the next sentence starts new ones
    subprocess.run([str(Path(spec["prefix"]) / "bin" / PACKAGE), "engines", "stop"], env=spec["env"], capture_output=True,
                   timeout=60, check=False, stdin=subprocess.DEVNULL)
    print(f"done: samvada {spec['new']['version']}; one step back: samvada update --back")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
