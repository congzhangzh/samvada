"""What a source folder calls itself: newer than the release it holds, older than the next one."""

import shutil
import subprocess

import pytest

import samvada
from samvada import cli, source
from samvada import update as U


@pytest.fixture
def folder(monkeypatch, tmp_path):
    """A source folder with one release in its log, as a git repo of its own."""
    package = tmp_path / "samvada/src/samvada"
    package.mkdir(parents=True)
    (package / "CHANGES.md").write_text("# What's new\n\n## Unreleased\n\n- x\n\n## 20261224.5\n\n## 20261224.3\n",
                                        encoding="utf-8")
    (tmp_path / "samvada/pyproject.toml").write_text(
        '[project]\nname = "samvada"\ndependencies = ["pytest>=8", "no_such-package>=3,<4"]\n', encoding="utf-8")
    monkeypatch.setattr(samvada, "__version__", "0.1.0")
    monkeypatch.setattr(source, "PACKAGE", package)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))  # never a repo (and its tags) the temp folder lies in
    return tmp_path / "samvada"


def git(folder, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-C", str(folder), *args],
                   check=True, capture_output=True)


@pytest.mark.skipif(not shutil.which("git"), reason="no git here")
def test_a_source_folder_is_the_last_release_plus_its_commit(folder, capsys):
    git(folder, "init", "-b", "main")
    git(folder, "add", ".")
    git(folder, "commit", "-m", "x")
    sha = source._git(folder, "rev-parse", "--short", "HEAD")
    assert source.version() == f"20261224.5+dev.{sha}"
    for word in ("version", "--version"):
        assert cli.main([word]) == 0
        assert capsys.readouterr().out == f"samvada 20261224.5+dev.{sha} (source folder {folder}, branch main)\n"
    with (folder / "src/samvada/CHANGES.md").open("a", encoding="utf-8") as f:
        f.write("more\n")
    assert source.version() == f"20261224.5+dev.{sha}.edited"


def test_it_sorts_after_its_release_and_before_the_next(folder):
    V = pytest.importorskip("packaging.version").Version
    for v in ("20261224.5+dev", "20261224.5+dev.cbcc52b", "20261224.5+dev.0123456.edited"):
        assert V("0.1.0") < V("20261224.5") < V(v) < V("20261224.6")


def test_without_git_it_still_names_the_release(folder, monkeypatch):
    monkeypatch.setattr(source, "_git", lambda *a: None)
    assert source.version() == "20261224.5+dev"
    assert source.describe() == f"20261224.5+dev (source folder {folder})"


def test_a_release_says_its_version_and_asks_git_nothing(folder, monkeypatch):
    monkeypatch.setattr(samvada, "__version__", "20261224.5")
    monkeypatch.setattr(source, "_git", lambda *a: pytest.fail("git was asked"))
    monkeypatch.setattr(samvada, "__commit__", "")
    assert source.describe() == "20261224.5" and source.missing() == []


def test_a_release_shows_its_commit_but_version_stays_as_the_old_updaters_check_it(monkeypatch, capsys):
    for m in (samvada, cli):
        monkeypatch.setattr(m, "__version__", "20261224.5")
    monkeypatch.setattr(samvada, "__commit__", "e01cc36" + "0" * 33)
    assert cli.main(["version"]) == 0 and capsys.readouterr().out == "samvada 20261224.5\n"
    assert cli.main(["--version"]) == 0 and capsys.readouterr().out == "samvada 20261224.5 (commit e01cc36)\n"


@pytest.mark.skipif(not shutil.which("git"), reason="no git here")
def test_newer_is_a_matter_of_history_not_of_the_number(folder):
    git(folder, "init", "-b", "main")
    git(folder, "add", ".")
    git(folder, "commit", "-m", "the release")
    git(folder, "tag", "v20261225.1")  # its tag wins over the log, which ends at 20261224.5
    git(folder, "commit", "--allow-empty", "-m", "work after it")
    assert source.holds("20261225.1")
    git(folder, "checkout", "--orphan", "other")
    git(folder, "commit", "--allow-empty", "-m", "a history without it")
    assert not source.holds("20261225.1")
    assert source.holds("20261224.5") and not source.holds("20261226.1")  # no tag: by the log


def test_a_package_the_source_needs_since_the_install_is_named(folder):
    assert source.missing() == ["no_such-package"]
    assert str(folder) in source.reinstall()


@pytest.mark.parametrize("newest, code, said", [("20261224.5", 0, "holds that release already"),
                                                ("20261225.1", 2, "git pull")])
def test_update_knows_a_source_folder_that_is_not_behind(folder, monkeypatch, tmp_path, capsys, newest, code, said):
    monkeypatch.setattr(U, "look", lambda state: {"version": newest, "notes": []})
    assert U.command([], tmp_path) == code
    got = capsys.readouterr()
    assert said in got.out + got.err and "installed: 20261224.5+dev" in got.out
