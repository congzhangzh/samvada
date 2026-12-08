"""Where Samvada keeps its state, its voices and its engines."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from pathlib import Path


def bundle_root() -> Path | None:
    """The standalone bundle this Python belongs to (DESIGN 8.2): its folder holds BUNDLE.json
    beside python/. Its voices and engines are then the bundle's, launcher or not: an agent's
    hook runs the bundle's python directly, without bin/samvada and the folders it sets."""
    root = Path(sys.prefix).resolve().parent
    return root if (root / "BUNDLE.json").is_file() else None


def bundle_profile() -> str | None:
    """The voice profile a standalone bundle starts on (BUNDLE.json's `profile`: `kokoro` for a
    bundle that carries both families); None outside a bundle or when it names none."""
    root = bundle_root()
    if root is None:
        return None
    import json
    try:
        name = json.loads((root / "BUNDLE.json").read_text(encoding="utf-8")).get("profile")
    except (OSError, ValueError, AttributeError):
        return None
    return name if isinstance(name, str) and name else None


def _xdg(env: Mapping[str, str], var: str, default: str) -> Path:
    value = env.get(var)
    return Path(value) if value else Path.home() / default


def state_dir(env: Mapping[str, str] = os.environ) -> Path:
    """Mute, languages, online mode, sessions, presence marks."""
    return _xdg(env, "XDG_STATE_HOME", ".local/state") / "samvada"


def legacy_state_dir(env: Mapping[str, str] = os.environ) -> Path:
    """The bash `speak` wrapper's state: read once for migration; its phone mark is still read."""
    return _xdg(env, "XDG_STATE_HOME", ".local/state") / "speak"


def config_dir(env: Mapping[str, str] = os.environ) -> Path:
    """The owner's own files: `voices.local.toml` (by hand only), `voices.toml` (the picker's
    record) and `tutor.toml` (setup's record)."""
    return _xdg(env, "XDG_CONFIG_HOME", ".config") / "samvada"


def owner_voices_file(env: Mapping[str, str] = os.environ) -> Path:
    """The owner's voice overrides: written by hand only; no Samvada command, `setup` or
    upgrade ever writes it (DESIGN 6.1)."""
    return config_dir(env) / "voices.local.toml"


def picked_voices_file(env: Mapping[str, str] = os.environ) -> Path:
    """The picker's record (`samvada voices pick`): Samvada writes it; `voices.local.toml`
    wins over it."""
    return config_dir(env) / "voices.toml"


def profiles_dir(env: Mapping[str, str] = os.environ) -> Path:
    """The owner's own profiles: `<name>.toml`, each over the built-in profile of that name;
    `samvada voices pick` writes the one in force."""
    return config_dir(env) / "profiles"


def profile_file(name: str, env: Mapping[str, str] = os.environ) -> Path:
    """The owner's file for a profile. For `like`, the picker's older `voices.toml` stands in
    while `profiles/like.toml` does not exist (the file before profiles)."""
    f = profiles_dir(env) / f"{name}.toml"
    legacy = picked_voices_file(env)
    if name == "like" and not f.exists() and legacy.is_file():
        return legacy
    return f


def data_dir(env: Mapping[str, str] = os.environ) -> Path:
    return _xdg(env, "XDG_DATA_HOME", ".local/share") / "samvada"


def install_voices_dir(env: Mapping[str, str] = os.environ) -> Path:
    """Where `samvada voices add` installs: $SAMVADA_VOICES, else the bundle's, else Samvada's
    data folder."""
    if env.get("SAMVADA_VOICES"):
        return Path(env["SAMVADA_VOICES"])
    bundle = bundle_root()
    return bundle / "voices" if bundle else data_dir(env) / "voices"


def voices_dirs(env: Mapping[str, str] = os.environ) -> list[Path]:
    """Where a language's model is looked for, in order; the first folder that has it wins.

    $SAMVADA_VOICES alone when set (a bundle's launcher sets it); a bundle's own folder alone
    when this Python is a bundle's. Else Samvada's own folder, then
    $PIPER_DIR or the folder the `speak` wrapper used, so voices installed by hand keep working.
    The engine runs with that folder as its cwd: Piper's Chinese phonemizer loads g2pW from
    its cwd, and would otherwise download a 113 MB copy into the caller's folder.
    """
    if env.get("SAMVADA_VOICES"):
        return [Path(env["SAMVADA_VOICES"])]
    if (bundle := bundle_root()) is not None:  # as the launcher sets it
        return [bundle / "voices"]
    legacy = Path(env["PIPER_DIR"]) if env.get("PIPER_DIR") else \
        _xdg(env, "XDG_DATA_HOME", ".local/share") / "piper"
    return [data_dir(env) / "voices", legacy]


def cache_dir(env: Mapping[str, str] = os.environ) -> Path:
    """Caches an engine may rebuild at any time (jieba's dictionary): never the temp folder."""
    return _xdg(env, "XDG_CACHE_HOME", ".cache") / "samvada"


def engines_dir(env: Mapping[str, str] = os.environ) -> Path:
    """Engine folders made by `samvada voices add`: $SAMVADA_ENGINES (a bundle's launcher sets
    it), else the bundle's, else Samvada's data folder."""
    if env.get("SAMVADA_ENGINES"):
        return Path(env["SAMVADA_ENGINES"])
    bundle = bundle_root()
    return bundle / "engines" if bundle else data_dir(env) / "engines"
