"""Which Samvada this is, in words.

A release stamps its version into __init__.py. A source folder (an editable install) keeps 0.1.0 there, which looks
older than any release though it is the newest code there is. It is shown as <the last release in CHANGES.md>+dev.<commit>
instead: by Python's version rules (PEP 440) that is newer than the release itself and older than the next one.
Only for people to read: __version__ stays what the code compares.

A commit's SHA has no order, its history has: a source folder is newer than a release when the release's commit is one
of its ancestors (holds()). A release carries the commit it was made from (__commit__).
"""

from __future__ import annotations

import re
import subprocess
import tomllib
from importlib import metadata
from pathlib import Path

import samvada

PACKAGE = Path(__file__).resolve().parent
RELEASE = re.compile(r"^## (\d{8}\.\d+)\s*$", re.M)


def root() -> Path | None:
    """The source folder this runs from (it holds pyproject.toml), or None for a release."""
    if samvada.__version__ != "0.1.0":
        return None
    top = PACKAGE.parents[1]
    return top if (top / "pyproject.toml").is_file() else None


def _git(top: Path, *args: str) -> str | None:
    try:
        r = subprocess.run(["git", "-C", str(top), *args], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=5, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def base() -> str:
    """The newest release the source folder holds: the first one in CHANGES.md."""
    try:
        m = RELEASE.search((PACKAGE / "CHANGES.md").read_text(encoding="utf-8"))
    except OSError:
        m = None
    return m[1] if m else samvada.__version__


def holds(release: str) -> bool:
    """Is that release in this source folder? By history where git knows its tag, else by the log of releases."""
    from .update import order
    top = root()
    tag = f"refs/tags/v{release}^{{commit}}"
    if top is not None and _git(top, "rev-parse", "--verify", "--quiet", tag):
        return _git(top, "merge-base", "--is-ancestor", tag, "HEAD") is not None
    return (order(base()) or (0, 0)) >= (order(release) or (0, 0))


def version() -> str:
    """The release's version, or 20261224.5+dev.cbcc52b for a source folder (.edited: with changes not committed)."""
    top = root()
    if top is None:
        return samvada.__version__
    sha = _git(top, "rev-parse", "--short", "HEAD")
    if not sha:
        return f"{base()}+dev"
    edited = _git(top, "status", "--porcelain", "--untracked-files=no", "--", str(PACKAGE))
    return f"{base()}+dev.{sha}" + (".edited" if edited else "")


def describe() -> str:
    """The version, and the commit of a release, or where a source folder is and its branch."""
    top = root()
    if top is None:
        return version() + (f" (commit {samvada.__commit__[:7]})" if samvada.__commit__ else "")
    branch = _git(top, "rev-parse", "--abbrev-ref", "HEAD")
    return f"{version()} (source folder {top}" + (f", branch {branch})" if branch else ")")


def missing() -> list[str]:
    """The packages the source folder needs by now and this install lacks: an editable install follows the code, but
    gets its packages only when it is installed."""
    top = root()
    if top is None:
        return []
    try:
        project = tomllib.loads((top / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    except (OSError, ValueError, KeyError):
        return []
    lacks = []
    for need in project.get("dependencies", []):
        name = re.match(r"[A-Za-z0-9._-]+", need)
        try:
            metadata.version(name[0])
        except metadata.PackageNotFoundError:
            lacks.append(name[0])
    return lacks


def reinstall() -> str:
    return f'uv tool install --force --editable "{root()}"'
