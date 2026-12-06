"""Read-only Steam library discovery and Steam URI launchers for Exanima."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import webbrowser
from pathlib import Path

EXANIMA_STEAM_APP_ID = "362490"
STEAM_RUN_EXANIMA_URI = "steam://rungameid/362490"
STEAM_CONTROLLER_CONFIG_URI = "steam://controllerconfig/362490"
STEAM_GLOBAL_CONTROLLER_SETTINGS_URI = "steam://open/settings/controller"
STEAM_EXANIMA_PROPERTIES_URI = "steam://gameproperties/362490"

_MODERN_LIBRARY_PATH_RE = re.compile(r'"path"\s+"([^"]+)"', re.IGNORECASE)
_LEGACY_LIBRARY_PATH_RE = re.compile(r'"(\d+)"\s+"([A-Za-z]:[^"]+)"')


def parse_libraryfolders_vdf(vdf_text: str) -> list[Path]:
    """Extract deduplicated Steam library root Paths from libraryfolders.vdf."""
    raw_paths: list[str] = []
    for match in _MODERN_LIBRARY_PATH_RE.finditer(vdf_text):
        raw_paths.append(match.group(1))
    for match in _LEGACY_LIBRARY_PATH_RE.finditer(vdf_text):
        raw_paths.append(match.group(2))

    seen: set[str] = set()
    roots: list[Path] = []
    for raw in raw_paths:
        unescaped = raw.replace("\\\\", "\\").strip()
        if not unescaped:
            continue
        key = os.path.normcase(unescaped.rstrip("\\/"))
        if key in seen:
            continue
        seen.add(key)
        roots.append(Path(unescaped))
    return roots


def find_steam_root() -> Path | None:
    """Locate the Windows Steam installation directory via the registry."""
    if sys.platform != "win32":
        return None

    import winreg

    candidates = (
        (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
    )
    for root_key, subkey, value_name in candidates:
        try:
            with winreg.OpenKey(root_key, subkey) as key:
                val, _ = winreg.QueryValueEx(key, value_name)
            if isinstance(val, str) and val.strip():
                candidate = Path(val.strip())
                if candidate.is_dir():
                    return candidate
        except OSError:
            continue
    return None


def find_steam_exanima_dir(steam_root: Path | None = None) -> Path | None:
    """Locate Steam's Exanima installation directory without modifying any files."""
    resolved_root = steam_root or find_steam_root()
    if resolved_root is None:
        return None

    library_roots: list[Path] = [resolved_root]
    vdf_path = resolved_root / "steamapps" / "libraryfolders.vdf"
    if vdf_path.is_file():
        try:
            vdf_text = vdf_path.read_text(encoding="utf-8", errors="replace")
            for lib in parse_libraryfolders_vdf(vdf_text):
                if lib not in library_roots:
                    library_roots.append(lib)
        except OSError:
            pass

    for lib_root in library_roots:
        game_dir = lib_root / "steamapps" / "common" / "Exanima"
        if (game_dir / "Exanima.exe").is_file():
            return game_dir
    return None


def open_steam_uri(uri: str) -> None:
    """Open a Steam client URI (e.g. steam://controllerconfig/362490)."""
    if sys.platform == "win32":
        os.startfile(uri)  # type: ignore[attr-defined]
    else:
        webbrowser.open(uri)


def launch_steam_exanima(manual_game_dir: Path | None = None, direct_exe: bool = False) -> None:
    """Launch singleplayer Exanima via Steam URI or directly from Exanima.exe."""
    if direct_exe and manual_game_dir is not None:
        exe_path = manual_game_dir.expanduser().resolve() / "Exanima.exe"
        if not exe_path.is_file():
            raise FileNotFoundError(f"Exanima.exe not found at: {exe_path}")
        subprocess.Popen([str(exe_path)], cwd=str(exe_path.parent))
        return
    open_steam_uri(STEAM_RUN_EXANIMA_URI)
