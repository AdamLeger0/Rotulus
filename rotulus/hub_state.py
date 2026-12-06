"""Persistent GUI hub state stored alongside config.toml without altering config schema."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path

from rotulus.paths import is_unsafe_mod_payload_path, resolve_config_path


@dataclass(slots=True)
class HubState:
    manual_steam_game_dir: str = ""
    manual_mod_dir: str = ""
    launch_singleplayer_via_steam: bool = True
    auto_check_updates: bool = True
    auto_start_sidecar_on_launch: bool = True


def resolve_hub_state_path(config_path: Path | None = None) -> Path:
    """Return the persistent hub.json path next to config.toml."""
    cfg = config_path if config_path is not None else resolve_config_path()
    return cfg.parent / "hub.json"


def load_hub_state(path: Path) -> HubState:
    """Load HubState from *path*, returning defaults if missing or invalid."""
    if is_unsafe_mod_payload_path(path) or not path.is_file():
        return HubState()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return HubState()
    if not isinstance(raw, dict):
        return HubState()

    return HubState(
        manual_steam_game_dir=str(raw.get("manual_steam_game_dir", "") or ""),
        manual_mod_dir=str(raw.get("manual_mod_dir", "") or ""),
        launch_singleplayer_via_steam=bool(raw.get("launch_singleplayer_via_steam", True)),
        auto_check_updates=bool(raw.get("auto_check_updates", True)),
        auto_start_sidecar_on_launch=bool(raw.get("auto_start_sidecar_on_launch", True)),
    )


def save_hub_state(state: HubState, path: Path) -> Path:
    """Atomically persist HubState as JSON at *path*."""
    if is_unsafe_mod_payload_path(path):
        raise ValueError(f"Refusing to write hub state inside protected mod payload path: {path}")

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(asdict(state), indent=2), encoding="utf-8")
    os.replace(tmp_path, path)
    return path
