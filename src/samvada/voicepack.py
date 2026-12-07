"""Voice packs to hand on: `samvada voices pack` writes the installed voices of some languages
into one zip, and `samvada voices add <lang> --from <that zip>` installs them on another
machine with no network (Boss Cong, 2026-12-07: "pack voice and unpack voice which quickly
transfer from one person to another").

The zip holds the files as they lie in the voices folder (under files/), a manifest
(SAMVADA-VOICES.json) and LICENSES.md, the terms of each voice. It is stored, not compressed:
the models are compressed already, and a stored member is read at disk speed.

Trust: a plain file is checked against Samvada's own voices.lock on both sides (its sha256 is
pinned), so a changed file never installs. Three pinned files are archives that `voices add`
unpacked (g2pW for zh, NLTK data for ja); the archive itself is gone, so those folders travel
as they are, each file with its sha256 in the manifest, checked on arrival. Engines never travel:
they belong to one platform and one Python (the receiver's `voices add` installs them).
"""

from __future__ import annotations

import json
import shutil
import time
import tomllib
import zipfile
from dataclasses import dataclass
from importlib import resources
from pathlib import Path, PurePosixPath

from . import __version__
from .packs import File, Lock, PackError, _sha256, mb

FORMAT = 1
MANIFEST = "SAMVADA-VOICES.json"
LICENSES = "LICENSES.md"
FILES = "files/"


def default_name(names: list[str]) -> str:
    return f"samvada-voices-{'-'.join(names)}-{time.strftime('%Y%m%d-%H%M%S')}.zip"


def _tree(folder: Path) -> dict[str, str]:
    """Every file under `folder`, by its path inside it (/), with its sha256."""
    return {p.relative_to(folder).as_posix(): _sha256(p)
            for p in sorted(folder.rglob("*")) if p.is_file()}


def _terms(names: list[str]) -> str:
    """LICENSES.md: each voice's terms from Samvada's own voice map (the voices the packs hold)."""
    data = tomllib.loads(resources.files("samvada").joinpath("voices.toml").read_text(encoding="utf-8"))
    out = ["# The voices in this pack and their terms", "",
           "Samvada's MIT license does not cover the voices: each keeps its own terms, below.",
           "Whoever passes this pack on, or uses it, follows them.", ""]
    for name in names:
        lang, _, kind = name.partition("-")
        t = data.get(lang, {})
        t = t.get("fallback", {}) if kind == "kokoro" else t
        out.append(f"## {name}: {t.get('engine', '?')} {Path(t.get('model', '?')).name}")
        out.append(f"- Terms: {t.get('license', 'not recorded')}")
        if t.get("license_url"):
            out.append(f"- Read them: {t['license_url']}")
        if t.get("credit"):
            out.append(f"- Credit line the terms ask for: {t['credit']}")
        out.append("")
    return "\n".join(out)


def pack(names: list[str], lock: Lock, home: Path, out: Path, log=print) -> Path:
    """Write the packs `names` (en, zh-kokoro...) from `home` into the zip `out`. Every file must
    be there as pinned (a plain file: its sha256 is checked now), else nothing is written.
    `out` is never overwritten."""
    if out.exists():
        raise PackError(f"{out} exists: pick another name (a pack is never overwritten)")
    manifest: dict = {"format": FORMAT, "samvada": __version__, "packs": {}}
    plan: list[tuple[Path, str]] = []  # (file on disk, its name in the zip)
    for name in names:
        files = lock.pack(name)
        if not files:
            raise PackError(f"no voice pack for {name} in voices.lock")
        entries = []
        for f in files:
            target = home / f.dest
            if f.unpack:
                if not target.is_dir():
                    raise PackError(f"{name}: {f.dest} is not in {home} (samvada voices add first)")
                tree = _tree(target)
                entries.append({"dest": f.dest, "sha256": f.sha256, "unpack": f.unpack, "tree": tree})
                plan += [(target / rel, FILES + f"{f.dest}/{rel}") for rel in tree]
            else:
                if not (target.is_file() and target.stat().st_size == f.size and _sha256(target) == f.sha256):
                    raise PackError(f"{name}: {f.dest} is missing or differs from voices.lock"
                                    f" (samvada voices add first)")
                entries.append({"dest": f.dest, "sha256": f.sha256, "size": f.size})
                plan.append((target, FILES + f.dest))
        manifest["packs"][name] = entries
        log(f"  {name}: {len(files)} files, {mb(sum(f.size for f in files))}")
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_name(out.name + ".part")
    part.unlink(missing_ok=True)  # a half-written pack of our own, from a run that died
    # strict_timestamps off: a file unpacked from a tar may say 1970, which zip cannot hold
    with zipfile.ZipFile(part, "w", zipfile.ZIP_STORED, allowZip64=True, strict_timestamps=False) as z:
        z.writestr(MANIFEST, json.dumps(manifest, indent=1, ensure_ascii=False) + "\n")
        z.writestr(LICENSES, _terms(names))
        for src, arc in plan:
            z.write(src, arc)
    part.replace(out)
    return out


def is_pack(path: Path) -> bool:
    if not (path.is_file() and zipfile.is_zipfile(path)):
        return False
    with zipfile.ZipFile(path) as z:
        return MANIFEST in z.namelist()


@dataclass
class _Entry:
    name: str  # in the zip
    sha256: str
    size: int


class VoicePack:
    """A pack made by `pack`, read where `voices add --from` reads a folder (packs.Downloads):
    find(size, sha256) gives a plain file, put_tree() an unpacked folder."""

    def __init__(self, path: Path, scratch: Path):
        self.path, self.scratch = path, scratch
        self.zip = zipfile.ZipFile(path)
        try:
            self.manifest = json.loads(self.zip.read(MANIFEST).decode("utf-8"))
        except (KeyError, ValueError) as e:
            raise PackError(f"{path.name}: not a Samvada voice pack ({e})") from None
        if self.manifest.get("format") != FORMAT:
            raise PackError(f"{path.name}: voice pack format {self.manifest.get('format')}; this"
                            f" Samvada reads {FORMAT} (upgrade Samvada)")
        self.plain: dict[tuple[int, str], _Entry] = {}
        self.trees: dict[tuple[str, str], dict[str, str]] = {}
        for entries in self.manifest.get("packs", {}).values():
            for e in entries:
                dest = str(PurePosixPath(e["dest"]))
                if "tree" in e:
                    self.trees[(dest, e["sha256"])] = e["tree"]
                else:
                    self.plain[(e["size"], e["sha256"])] = _Entry(FILES + dest, e["sha256"], e["size"])
        self.used: set[str] = set()
        self.extracted: list[Path] = []
        self.folder = path  # what the messages name

    def names(self) -> list[str]:
        return list(self.manifest.get("packs", {}))

    def find(self, size: int, sha256: str) -> Path | None:
        """The plain file pinned with this size and sha256, extracted next to where it goes
        (add_from checks it against voices.lock again)."""
        e = self.plain.get((size, sha256))
        if e is None:
            return None
        self.scratch.mkdir(parents=True, exist_ok=True)
        out = self.scratch / f".{sha256[:16]}.voicepack"
        with self.zip.open(e.name) as src, open(out, "wb") as dst:
            shutil.copyfileobj(src, dst, 1 << 20)
        self.extracted.append(out)
        self.used.add(e.name)
        return out

    def take(self, src: Path, out: Path) -> None:
        src.replace(out)  # extracted for this alone: moved, not copied

    def label(self, src: Path) -> str:
        return self.path.name

    def has_tree(self, f: File) -> bool:
        return (str(PurePosixPath(f.dest)), f.sha256) in self.trees

    def put_tree(self, f: File, home: Path) -> int:
        """Put an unpacked folder in place in `home`, each file checked against the manifest;
        nothing is put unless every file matches. Returns its bytes."""
        tree = self.trees[(str(PurePosixPath(f.dest)), f.sha256)]
        target = home / f.dest
        staging = target.with_name(f".{target.name}.voicepack")
        shutil.rmtree(staging, ignore_errors=True)
        total = 0
        try:
            for rel, sha in tree.items():
                out = (staging / rel).resolve()
                if not out.is_relative_to(staging.resolve()):
                    raise PackError(f"{self.path.name}: {f.dest}/{rel} escapes its folder")
                out.parent.mkdir(parents=True, exist_ok=True)
                with self.zip.open(FILES + f"{f.dest}/{rel}") as src, open(out, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
                if _sha256(out) != sha:
                    raise PackError(f"{self.path.name}: {f.dest}/{rel} does not match its manifest")
                total += out.stat().st_size
        except (KeyError, OSError) as e:
            shutil.rmtree(staging, ignore_errors=True)
            raise PackError(f"{self.path.name}: {f.dest}: {e}") from None
        except PackError:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():  # a broken copy in the way: kept aside, never deleted
            from .packs import _backup_slot, _move_aside
            _move_aside(target, _backup_slot(home) / f.dest)
        staging.replace(target)
        return total

    def wrong(self) -> list[Path]:
        return []

    def close(self) -> None:
        self.zip.close()
        for p in self.extracted:
            p.unlink(missing_ok=True)  # our own extraction, not the owner's file
