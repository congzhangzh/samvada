"""release/build_wheels.py: what runs only on the Windows ARM runner, checked here."""

import os
import shutil
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "release"))
import build_wheels  # noqa: E402


@pytest.fixture
def windows_unlink(monkeypatch):
    """Windows' rule on any system: a read-only file cannot be deleted (WinError 5)."""
    real = os.unlink

    def unlink(path, *, dir_fd=None):
        kw = {} if dir_fd is None else {"dir_fd": dir_fd}
        if not os.stat(path, follow_symlinks=False, **kw).st_mode & stat.S_IWUSR:
            raise PermissionError(13, "Access is denied", os.fspath(path))
        real(path, **kw)

    monkeypatch.setattr(os, "unlink", unlink)


def test_remove_tree_takes_gits_read_only_packs(tmp_path, windows_unlink):
    build = tmp_path / "build"
    pack = build / "espeak_ng" / ".git" / "objects" / "pack" / "pack-1.idx"
    pack.parent.mkdir(parents=True)
    pack.write_bytes(b"x")
    pack.chmod(stat.S_IREAD)
    with pytest.raises(PermissionError):  # what scikit-build-core does (20261212.4)
        shutil.rmtree(build)
    build_wheels.remove_tree(build)
    assert not build.exists()


def test_remove_tree_of_nothing(tmp_path):
    build_wheels.remove_tree(tmp_path / "build")
