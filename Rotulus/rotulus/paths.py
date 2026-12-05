"""Update-safe persistent path resolution and mod-payload write guards."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

PROTECTED_PAYLOAD_FILENAMES = frozenset(
    {
        "winmm.dll",
        "exanima_coop.dll",
        "coop_launcher.dll",
        "exanima.exe",
        "exanima co-op.exe",
    }
)


def resolve_config_path(
    explicit_path: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Path:
    """Resolve the persistent controller configuration path.

    Priority:
      1. Explicit CLI/API path
      2. ``ROTULUS_CONFIG_PATH`` environment variable
      3. ``%APPDATA%\\ExanimaCoop\\controller\\config.toml``
      4. ``~/.config/rotulus/config.toml`` fallback
    """
    env_map = os.environ if env is None else env

    if explicit_path is not None and str(explicit_path).strip():
        return Path(explicit_path).expanduser()

    env_override = env_map.get("ROTULUS_CONFIG_PATH", "").strip()
    if env_override:
        return Path(env_override).expanduser()

    appdata = env_map.get("APPDATA", "").strip()
    if appdata:
        return Path(appdata) / "ExanimaCoop" / "controller" / "config.toml"

    return Path.home() / ".config" / "rotulus" / "config.toml"


def resolve_log_path(config_path: Path) -> Path:
    """Return the persistent log file path adjacent to the user's config file."""
    return config_path.parent / "logs" / "rotulus.log"


def is_unsafe_mod_payload_path(path: Path) -> bool:
    """Return True if *path* targets protected mod/game payload locations.

    Prevents Rotulus from ever writing configs or logs into ``gui/game-files/``
    (which gets replaced during mod updates) or overwriting mod/game binaries.
    """
    normalized_parts = [part.lower() for part in path.parts]
    if path.name.lower() in PROTECTED_PAYLOAD_FILENAMES:
        return True

    for idx in range(len(normalized_parts) - 1):
        if normalized_parts[idx] == "gui" and normalized_parts[idx + 1] == "game-files":
            return True

    if "game-files" in normalized_parts:
        return True

    return False
