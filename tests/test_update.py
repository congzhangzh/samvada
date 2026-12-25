"""samvada update: who is asked and when, what may be installed, and the way back. No network, no uv."""

from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

import samvada
from samvada import cli, update as U

OLD, NEW = "20261222.1", "20261224.1"
FILE = f"samvada-{NEW}-py3-none-any.whl"
URL = f"https://files.pythonhosted.org/packages/aa/bb/{FILE}"
posix = pytest.mark.skipif(sys.platform == "win32", reason="on Windows samvada update only says what to run")


def wheel(body: str = "NEW = 1\n") -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("samvada/__init__.py", body)
        z.writestr(f"samvada-{NEW}.dist-info/RECORD", "theirs")
    return b.getvalue()


WHEEL = wheel()


def index(version=NEW, **kw) -> dict:
    u = {"filename": f"samvada-{version}-py3-none-any.whl", "url": URL.replace(NEW, version),
         "digests": {"sha256": hashlib.sha256(WHEEL).hexdigest()}, "yanked": False}
    return {"info": {"version": version, "yanked": False}, "urls": [u | kw]}


def bundle(signed=True, **kw) -> dict:
    return {"publisher": {"kind": "GitHub", "repository": U.REPO, "workflow": U.WORKFLOW} | kw,
            "attestations": [{"version": 1}] if signed else []}


class Net:
    def __init__(self, idx=None, prov=None, file=WHEEL):
        self.asked, self.file, self.idx = [], file, idx or index()
        self.prov = {"attestation_bundles": [bundle()]} if prov is None else prov

    def __call__(self, url, most, timeout=15, patient=False):
        self.asked.append(url)
        if url == U.INDEX:
            return json.dumps(self.idx).encode()
        if url.startswith("https://raw.githubusercontent.com/"):
            return f"# x\n\n## {NEW}\n\n- **A `command`** for it.\n\n## {OLD}\n\n- **Old**\n".encode()
        if "/integrity/" in url:
            return json.dumps(self.prov).encode()
        if isinstance(self.file, Exception):
            raise self.file
        return self.file


@pytest.fixture
def old(monkeypatch, tmp_path):
    monkeypatch.setattr(samvada, "__version__", OLD)
    monkeypatch.setattr(cli, "__version__", OLD)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    monkeypatch.delenv("CI", raising=False)


@pytest.fixture
def tool(tmp_path, monkeypatch, old):
    """Samvada as `uv tool install 'samvada[online]'` leaves it."""
    prefix = tmp_path / "tools" / "samvada"
    site = prefix / "lib/python3.14/site-packages/samvada"
    site.mkdir(parents=True)
    (site / "__init__.py").write_text("OLD = 1\n", encoding="utf-8")
    (prefix / "bin").mkdir()
    (prefix / "bin" / "samvada").write_text("old", encoding="utf-8")
    (tmp_path / "links").mkdir()
    (tmp_path / "links" / "samvada").symlink_to(prefix / "bin" / "samvada")
    (prefix / "uv-receipt.toml").write_text(
        '[tool]\nrequirements = [{ name = "samvada", extras = ["online"] }]\npython = "3.14"\nentrypoints = [\n'
        f'    {{ name = "samvada", install-path = "{tmp_path}/links/samvada", from = "samvada" }},\n]\n', encoding="utf-8")
    monkeypatch.setattr(U.sys, "prefix", str(prefix))
    monkeypatch.setattr(U.shutil, "which", lambda n: "/usr/bin/uv" if n == "uv" else None)
    return prefix


class Machine:
    """uv, the attestation tool and the installed command, as programs that are run."""

    def __init__(self, prefix: Path, signed=0, uv=0, trial=0, installs=WHEEL, tries=WHEEL, starts=True):
        self.prefix, self.signed, self.uv, self.installs, self.starts, self.ran = prefix, signed, uv, installs, starts, []
        self.trial, self.tries, self.untouched_after_trial = trial, tries, None  # the trial's exit code, what it installs

    def is_new(self):
        return "NEW" in (self.prefix / "lib/python3.14/site-packages/samvada/__init__.py").read_text(encoding="utf-8")

    def run(self, cmd, **kw):
        self.ran.append(cmd)
        code, out, err = 0, "", ""
        if "verify" in cmd:
            code, err = self.signed, "Verification failed"
        elif cmd[1:3] == ["tool", "install"] and kw["env"]["UV_TOOL_DIR"] != str(self.prefix.parent):  # the trial
            assert "--offline" not in cmd and str(self.prefix.parent) not in kw["env"]["UV_TOOL_BIN_DIR"]
            code, err = self.trial, "error: no route"
            if isinstance(code, BaseException):
                raise code
            with zipfile.ZipFile(io.BytesIO(self.tries)) as z:
                z.extractall(Path(kw["env"]["UV_TOOL_DIR"]) / "samvada/lib/python3.14/site-packages")
            self.untouched_after_trial = not self.is_new() and (self.prefix / "bin" / "samvada").read_text(encoding="utf-8") == "old"
        elif cmd[1:3] == ["tool", "install"]:
            assert "--offline" in cmd  # the program's place: nothing may wait for a network here
            code, err = self.uv, "error: no space"
            (self.prefix / "bin" / "samvada").unlink()  # half done, as a failed one may be
            if not code:
                with zipfile.ZipFile(io.BytesIO(self.installs)) as z:
                    z.extractall(self.prefix / "lib/python3.14/site-packages")
                (self.prefix / "bin" / "samvada").write_text("new", encoding="utf-8")
        elif cmd[-1] == "version":
            ok = self.starts or not self.is_new()
            code, out, err = int(not ok), f"samvada {NEW if self.is_new() else OLD}\n" if ok else "", "ImportError: x"
        return subprocess.CompletedProcess(cmd, code, out, err)


def go(state: Path, m: Machine, net: Net, *args: str, monkeypatch) -> tuple[int, str]:
    """`samvada update --yes`, the work done in this process. (exit code, why not)"""
    why = ""

    def run(cmd, env):
        nonlocal why
        try:
            U.work(json.loads(Path(cmd[-1]).read_text(encoding="utf-8")), Path(cmd[-1]).parent, net, m.run, lambda *a: None)
            return 0
        except U.Refused as e:
            why = e.key
            return 1
    monkeypatch.setattr(U, "fetch", net)
    return U.command(["--yes", *args], state, run), why


# ---- who is asked, and when ----

def tty(monkeypatch, yes=True):
    for s in ("stdin", "stdout", "stderr"):
        monkeypatch.setattr(getattr(sys, s), "isatty", lambda: yes, raising=False)


def test_off_by_default_nobody_is_asked_and_nothing_is_said(tmp_path, old, monkeypatch, capsys):
    tty(monkeypatch)
    spawned = []
    U.after(tmp_path, {}, lambda *a, **k: spawned.append(a))
    U.remember(tmp_path, found={"version": NEW})  # `samvada update --check` by hand; the switch is still off
    U.after(tmp_path, {}, lambda *a, **k: spawned.append(a))
    assert not spawned and capsys.readouterr().err == "" and U.waiting(tmp_path) == ""


def test_on_one_line_and_one_look_a_day_at_a_terminal_only(tmp_path, old, monkeypatch, capsys):
    spawned = []

    def after(env=None, now=1e9):
        U.after(tmp_path, env or {}, lambda cmd, **k: spawned.append(cmd), now=now)
    U.remember(tmp_path, auto=True)
    tty(monkeypatch, False)
    after()
    tty(monkeypatch)
    after({"CI": "true"})
    assert not spawned
    after()
    after(now=1e9 + 60)
    assert len(spawned) == 1 and spawned[0][-2:] == ["update", "--look"]
    after(now=1e9 + U.DAY + 1)
    assert len(spawned) == 2 and capsys.readouterr().err == ""
    U.remember(tmp_path, found={"version": NEW})
    after(now=1e9 + U.DAY + 2)
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and NEW in err
    tty(monkeypatch, False)
    after(now=1e9 + U.DAY + 3)
    assert capsys.readouterr().err == ""


def test_the_look_beside_is_silent_without_a_network(tmp_path, old, monkeypatch, capsys):
    def none(url, most, timeout=15):
        raise U.Refused("net", why="no route")
    monkeypatch.setattr(U, "fetch", none)
    assert U.command(["--look"], tmp_path) == 0
    got = capsys.readouterr()
    assert got.out == got.err == ""


def test_the_exit_code_and_the_output_of_a_command_never_change(old, monkeypatch, capsys):
    monkeypatch.setattr(U, "after", lambda *a, **k: (_ for _ in ()).throw(OSError("disk")))
    assert cli.main(["version"]) == 0 and capsys.readouterr().out == f"samvada {OLD}\n"
    assert cli.main(["update", "--what"]) == 2


def test_status_says_it_only_with_the_switch_on(env):
    d = Path(env.vars["XDG_STATE_HOME"]) / "samvada" / "update"
    code = ("import samvada, sys; samvada.__version__ = '%s'\nfrom samvada import cli; sys.exit(cli.main(['status']))" % OLD)
    for auto, said in ((False, False), (True, True)):
        d.mkdir(parents=True, exist_ok=True)
        (d / "memory.json").write_text(json.dumps({"auto": auto, "found": {"version": NEW}}), encoding="utf-8")
        r = env.run(cmd=[sys.executable, "-c", code])
        assert r.returncode == 0 and (f"update: {NEW} is out" in r.stdout) is said, r.stdout + r.stderr


@pytest.mark.parametrize("v", [OLD, "20261222.0", "20251231.9"])
def test_never_the_same_or_an_older_one(tmp_path, old, v):
    assert U.look(tmp_path, Net(index(v))) is None


@pytest.mark.parametrize("bad", [{"info": {}}, index(yanked=True), index(url="https://example.com/" + FILE),
                                 index(digests={"sha256": "x"}), index("20261224.1rc1"), []])
def test_an_odd_answer_is_refused(tmp_path, old, bad):
    with pytest.raises(U.Refused):
        U.look(tmp_path, Net(bad or [1]))


# ---- a bad line ----

class Line:
    """A server of one file, and a line that breaks after each of these many bytes (None: sends all; an error: raises)."""

    def __init__(self, data, breaks, ranges=True):
        self.data, self.breaks, self.ranges, self.asked = data, iter(breaks), ranges, []

    def open(self, req, timeout):
        n = next(self.breaks)
        if isinstance(n, Exception):
            raise n
        said = req.get_header("Range")
        at = int(said[6:-1]) if said else 0
        self.asked.append(at)
        at = at if self.ranges else 0

        class R(io.BytesIO):
            status, headers = (206 if at else 200), {"Content-Length": str(len(self.data) - at)}

            def read1(self, size=-1):
                if n is not None and self.tell() >= n:
                    raise TimeoutError("The read operation timed out")
                return super().read1(size if n is None else min(size, n - self.tell()))
        return R(self.data[at:])


def _patient(monkeypatch, line, most=10**6):
    monkeypatch.setattr(U.urllib.request, "build_opener", lambda *a: line)
    waits = []
    return U.fetch("https://files.pythonhosted.org/x", most, 60, True, sleep=waits.append), waits


def test_a_broken_line_goes_on_where_it_stopped(monkeypatch):
    data = bytes(range(256)) * 1000
    line = Line(data, [70_000, U.urllib.request.URLError("no route"), 0, 100_000, None])
    got, waits = _patient(monkeypatch, line)
    assert got == data and line.asked == [0, 70_000, 70_000, 170_000] and waits == [1, 2, 4, 1]
    line = Line(data, [70_000, None], ranges=False)  # a server that sends the whole file again
    assert _patient(monkeypatch, line)[0] == data


def test_a_dead_line_gives_up_and_a_no_is_a_no(monkeypatch):
    data = b"x" * 1000
    with pytest.raises(U.Refused, match="timed out"):
        _patient(monkeypatch, line := Line(data, [500] + [0] * 50))
    assert len(line.asked) == 1 + U.AGAIN
    gone = U.urllib.error.HTTPError("https://x", 404, "Not Found", {}, None)
    with pytest.raises(U.Refused, match="Not Found"):
        _patient(monkeypatch, Line(data, [gone]))
    with pytest.raises(U.Refused, match="too long"):
        _patient(monkeypatch, Line(data, [None]), most=999)
    monkeypatch.setattr(U.urllib.request, "build_opener", lambda *a: Line(data, [500]))
    with pytest.raises(U.Refused, match="timed out"):  # a look asks once
        U.fetch("https://pypi.org/x", 10**6)


# ---- the update ----

@posix
def test_an_update_and_one_step_back(tmp_path, tool, monkeypatch, capsys):
    m, net = Machine(tool), Net()
    assert go(tmp_path, m, net, monkeypatch=monkeypatch) == (0, "") and m.is_new()
    out = capsys.readouterr().out
    assert OLD in out and NEW in out and "A command" in out
    check = next(c for c in m.ran if "verify" in c)
    trial, install = (c for c in m.ran if c[1:3] == ["tool", "install"])
    assert f"https://github.com/{U.REPO}" in check and m.ran.index(check) < m.ran.index(trial) < m.ran.index(install)
    assert m.untouched_after_trial and trial[-1] == install[-1] == f"samvada[online]>={NEW}"  # their extras stay; never ==, which pins them
    asked = len(net.asked)
    monkeypatch.setattr(samvada, "__version__", NEW)
    assert go(tmp_path, m, net, "--back", monkeypatch=monkeypatch) == (0, "") and not m.is_new()
    assert len(net.asked) == asked
    monkeypatch.setattr(samvada, "__version__", OLD)
    assert U.back_to(tmp_path, U.installed()) == NEW


@posix
@pytest.mark.parametrize("net,signed,key", [
    (Net(file=WHEEL + b"x"), 0, "sum"),
    (Net(file=U.Refused("net", why="cut short")), 0, "net"),
    (Net(), 1, "sign"),
    (Net(prov={"attestation_bundles": [bundle(repository="someone/else")]}), 0, "sign"),
    (Net(prov={"attestation_bundles": [bundle(workflow="other.yml")]}), 0, "sign"),
    # no signature at all: PyPA's tool loops over nothing and says OK
    (Net(prov={"attestation_bundles": []}), 0, "sign"),
    (Net(prov={"attestation_bundles": [bundle(signed=False)]}), 0, "sign"),
    (Net(prov={"attestation_bundles": [bundle(), bundle(signed=False)]}), 0, "sign")])
def test_a_file_that_is_not_ours_changes_nothing(tmp_path, tool, monkeypatch, net, signed, key):
    m = Machine(tool, signed=signed)
    assert go(tmp_path, m, net, monkeypatch=monkeypatch) == (1, key) and not m.is_new()
    assert not any(c[1:3] == ["tool", "install"] for c in m.ran)


@posix
@pytest.mark.parametrize("bad,key", [({"uv": 2}, "uv"), ({"starts": False}, "no_start"),
                                     ({"installs": wheel("NEW = 1; other()\n")}, "differs")])
def test_a_failure_puts_the_old_one_back(tmp_path, tool, monkeypatch, bad, key):
    m = Machine(tool, **bad)
    assert go(tmp_path, m, Net(), monkeypatch=monkeypatch) == (1, key) and not m.is_new()
    assert (tmp_path / "links" / "samvada").read_text(encoding="utf-8") == "old"
    assert U.back_to(tmp_path, U.installed()) == ""


@posix
@pytest.mark.parametrize("trial,tries,key", [
    (2, WHEEL, "uv"), (0, wheel("NEW = 1; other()\n"), "differs"),
    (subprocess.TimeoutExpired(["uv"], 7200), WHEEL, "slow"), (KeyboardInterrupt(), WHEEL, "stopped")])
def test_nothing_is_touched_until_everything_was_fetched_and_checked(tmp_path, tool, monkeypatch, trial, tries, key):
    m = Machine(tool, trial=trial, tries=tries)
    assert go(tmp_path, m, Net(), monkeypatch=monkeypatch) == (1, key) and not m.is_new()
    assert (tmp_path / "links" / "samvada").read_text(encoding="utf-8") == "old" and U.back_to(tmp_path, U.installed()) == ""
    assert len([c for c in m.ran if c[1:3] == ["tool", "install"]]) == 1


@posix
def test_it_asks_once_and_never_without_a_terminal(tmp_path, tool, monkeypatch, capsys):
    monkeypatch.setattr(U, "fetch", Net())
    ran = []
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    assert U.command([], tmp_path, lambda *a: ran.append(a) or 0) == 2 and "--yes" in capsys.readouterr().err
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda q: "")
    assert U.command([], tmp_path, lambda *a: ran.append(a) or 0) == 1 and not ran
    assert U.command(["--check"], tmp_path, lambda *a: ran.append(a) or 0) == 10 and not ran


def test_installed_another_way_is_never_overwritten(tmp_path, tool, monkeypatch, capsys):
    monkeypatch.setattr(U, "fetch", Net())
    r = tool / "uv-receipt.toml"
    plain = r.read_text(encoding="utf-8")

    def says(kind, words):
        assert U.installed()["kind"] == kind
        assert U.command(["--yes"], tmp_path, lambda *a: pytest.fail("ran")) == 2
        assert words in capsys.readouterr().err
    for more in ('{ name = "samvada", editable = "/x" }', '{ name = "samvada" }, { name = "samvada-voice-en" }'):
        r.write_text(plain.replace('{ name = "samvada", extras = ["online"] }', more), encoding="utf-8")
        says("uv-own", "uv tool upgrade samvada")
    r.write_text(plain, encoding="utf-8")
    monkeypatch.setattr(U.sys, "platform", "win32")
    says("windows", f'"samvada[online]>={NEW}"')
    r.unlink()
    says("pip", "pip install -U samvada")
    monkeypatch.setattr(U.sys, "prefix", str(tmp_path / "pipx" / "venvs" / "samvada"))
    says("pipx", "pipx upgrade samvada")
    from samvada import paths
    monkeypatch.setattr(paths, "bundle_root", lambda: tmp_path)
    says("bundle", U.RELEASES)
    monkeypatch.setattr(paths, "bundle_root", lambda: None)
    monkeypatch.setattr(samvada, "__version__", "0.1.0")
    from samvada import source
    monkeypatch.setattr(source, "holds", lambda v: False)  # a source folder behind that release
    says("source", "git pull")
    assert U.command(["--check"], tmp_path) == 0 and U.waiting(tmp_path) == ""


@posix
def test_the_work_runs_alone_and_ctrl_c_never_stops_it_half_way(tmp_path):
    import shutil
    import signal
    import time
    d = tmp_path / "update"
    (d / "work-x").mkdir(parents=True)
    shutil.copy(U.__file__, d / "update.py")
    (d / "child.py").write_text(
        "import sys, time, pathlib\nsys.path.insert(0, str(pathlib.Path(__file__).parent))\nimport update as U\n"
        "d = pathlib.Path(__file__).parent\n"
        "def work(spec, here, no_way_out):\n    no_way_out(); (d / 'began').touch(); time.sleep(1.2); (d / 'ended').touch()\n"
        "U.work = work\nsys.exit(U.main([sys.argv[1]]))\n", encoding="utf-8")
    (tmp_path / "p/bin").mkdir(parents=True)
    (tmp_path / "p/bin/samvada").symlink_to("/bin/true")
    U._write(d / "work-x/spec.json", {"folder": str(d), "env": {}, "prefix": str(tmp_path / "p"), "have": OLD,
                                      "new": {"version": NEW}, "back": False})
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import update as U, os\n"
            "sys.exit(U._to_its_end([sys.executable, *sys.argv[2:]], dict(os.environ)))")
    p = subprocess.Popen([sys.executable, "-c", code, str(d), str(d / "child.py"), str(d / "work-x/spec.json")],
                         start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    end = time.time() + 20
    while not (d / "began").exists() and time.time() < end:
        time.sleep(0.05)
    assert (d / "began").exists()
    for _ in range(2):
        os.killpg(p.pid, signal.SIGINT)
        time.sleep(0.4)
    assert p.wait(20) == 0 and (d / "ended").exists()


@posix
def test_ctrl_c_stops_the_work_while_nothing_is_changed(tmp_path):
    """The real process, in its download: it ends at once and says so."""
    import shutil
    import signal
    import time
    d = tmp_path / "update"
    w = d / "work-x"
    w.mkdir(parents=True)
    shutil.copy(U.__file__, d / "update.py")
    U._write(w / "spec.json", {"folder": str(d), "prefix": str(tmp_path / "p"), "env": {}, "have": OLD, "back": False,
                               "new": {"version": NEW, "file": "f.whl", "url": "https://x/f.whl"}})
    code = ("import sys, time, functools\nsys.path.insert(0, sys.argv[1])\nimport update as U\n"
            "def slow(*a):\n    open(sys.argv[1] + '/began', 'w').close(); time.sleep(30)\n"
            "U.work = functools.partial(U.work, get=slow)\nsys.exit(U.main([sys.argv[2]]))")
    p = subprocess.Popen([sys.executable, "-c", code, str(d), str(w / "spec.json")], stdout=subprocess.DEVNULL,
                         stderr=subprocess.PIPE, text=True, encoding="utf-8")
    end = time.time() + 20
    while not (d / "began").exists() and time.time() < end:
        time.sleep(0.05)
    p.send_signal(signal.SIGINT)
    err = p.communicate(timeout=10)[1]
    assert p.returncode == 1 and err == f"samvada: stopped, as you asked; nothing was changed. {OLD} stays.\n"
