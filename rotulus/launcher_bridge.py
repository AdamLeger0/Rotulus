"""Read-only inspection and non-invasive launcher bridge for UnofficialExanimaMPMod."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

EXPECTED_LAUNCHER_EXE = "Exanima Co-op.exe"
EXPECTED_COOP_LAUNCHER_DLL = Path("gui") / "coop_launcher.dll"
EXPECTED_GUI_DIR = Path("gui") / "exanima_coop_gui"
EXPECTED_STEAMJOIN = EXPECTED_GUI_DIR / "steamjoin.py"
EXPECTED_HANDOFF = EXPECTED_GUI_DIR / "handoff.py"
EXPECTED_GAME_FILES_DIR = Path("gui") / "game-files"
EXPECTED_WINMM_DLL = EXPECTED_GAME_FILES_DIR / "winmm.dll"
EXPECTED_COOP_DLL = EXPECTED_GAME_FILES_DIR / "exanima_coop.dll"


@dataclass(frozen=True, slots=True)
class ModLayoutReport:
    mod_dir: Path
    exists: bool
    launcher_exe_present: bool
    coop_launcher_dll_present: bool
    gui_dir_present: bool
    steamjoin_present: bool
    handoff_present: bool
    game_files_dir_present: bool
    winmm_dll_present: bool
    exanima_coop_dll_present: bool
    payload_sha256: dict[str, str]

    @property
    def is_valid_layout(self) -> bool:
        return (
            self.exists
            and self.launcher_exe_present
            and self.coop_launcher_dll_present
            and self.gui_dir_present
            and self.game_files_dir_present
            and self.winmm_dll_present
            and self.exanima_coop_dll_present
        )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def inspect_coop_mod_dir(mod_dir: Path) -> ModLayoutReport:
    """Inspect a Veliathon/UnofficialExanimaMPMod directory without modifying any file."""
    resolved = mod_dir.expanduser().resolve()
    exists = resolved.is_dir()

    payload_hashes: dict[str, str] = {}
    winmm_path = resolved / EXPECTED_WINMM_DLL
    coop_dll_path = resolved / EXPECTED_COOP_DLL
    launcher_dll_path = resolved / EXPECTED_COOP_LAUNCHER_DLL

    for label, candidate in (
        ("gui/game-files/winmm.dll", winmm_path),
        ("gui/game-files/exanima_coop.dll", coop_dll_path),
        ("gui/coop_launcher.dll", launcher_dll_path),
    ):
        if candidate.is_file():
            payload_hashes[label] = _sha256_file(candidate)

    return ModLayoutReport(
        mod_dir=resolved,
        exists=exists,
        launcher_exe_present=(resolved / EXPECTED_LAUNCHER_EXE).is_file(),
        coop_launcher_dll_present=launcher_dll_path.is_file(),
        gui_dir_present=(resolved / EXPECTED_GUI_DIR).is_dir(),
        steamjoin_present=(resolved / EXPECTED_STEAMJOIN).is_file(),
        handoff_present=(resolved / EXPECTED_HANDOFF).is_file(),
        game_files_dir_present=(resolved / EXPECTED_GAME_FILES_DIR).is_dir(),
        winmm_dll_present=winmm_path.is_file(),
        exanima_coop_dll_present=coop_dll_path.is_file(),
        payload_sha256=payload_hashes,
    )


def resolve_mod_dir(explicit_mod_dir: str | None, configured_mod_dir: str | None = None) -> Path | None:
    """Resolve the UnofficialExanimaMPMod directory from CLI flag or config."""
    for candidate in (explicit_mod_dir, configured_mod_dir):
        if candidate is not None and candidate.strip():
            return Path(candidate).expanduser()
    return None


def _is_uemm_dir(path: Path) -> bool:
    try:
        return path.is_dir() and (path / EXPECTED_LAUNCHER_EXE).is_file()
    except OSError:
        return False


def _scan_json_strings(node: object, out: list[str]) -> None:
    if isinstance(node, str):
        out.append(node)
    elif isinstance(node, dict):
        for val in node.values():
            _scan_json_strings(val, out)
    elif isinstance(node, list):
        for item in node:
            _scan_json_strings(item, out)


def find_uemm_mod_dir(
    configured_mod_dir: str | None = None,
    steam_game_dir: Path | None = None,
    appdata: str | None = None,
) -> Path | None:
    """Auto-discover a Veliathon/UnofficialExanimaMPMod directory (read-only, shallow scan)."""
    if configured_mod_dir and configured_mod_dir.strip():
        candidate = Path(configured_mod_dir.strip()).expanduser()
        if _is_uemm_dir(candidate):
            return candidate.resolve()

    appdata_dir = appdata if appdata is not None else os.environ.get("APPDATA", "")
    if appdata_dir.strip():
        launcher_json = Path(appdata_dir) / "ExanimaCoop" / "launcher.json"
        if launcher_json.is_file():
            try:
                parsed = json.loads(launcher_json.read_text(encoding="utf-8"))
                strings: list[str] = []
                _scan_json_strings(parsed, strings)
                for raw in strings:
                    p = Path(raw.strip())
                    if _is_uemm_dir(p):
                        return p.resolve()
                    if p.name.lower() == EXPECTED_LAUNCHER_EXE.lower() and _is_uemm_dir(p.parent):
                        return p.parent.resolve()
            except (OSError, json.JSONDecodeError, ValueError):
                pass

    roots: list[Path] = []
    user_home = Path.home()
    for rel in ("Desktop", "Downloads", "Documents"):
        roots.append(user_home / rel)
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        roots.append(Path(local_app))
    for fixed in (Path("C:/Games"), Path("D:/Games")):
        roots.append(fixed)
    if steam_game_dir is not None:
        roots.append(steam_game_dir.parent)
        roots.append(steam_game_dir.parent.parent)

    keywords = ("exanima", "coop", "co-op", "uemm", "mpmod")
    seen: set[str] = set()
    for root in roots:
        if not root.is_dir():
            continue
        norm_root = os.path.normcase(str(root))
        if norm_root in seen:
            continue
        seen.add(norm_root)

        if _is_uemm_dir(root):
            return root.resolve()
        try:
            depth1 = [p for p in root.iterdir() if p.is_dir()]
        except OSError:
            continue
        for child in depth1:
            if _is_uemm_dir(child):
                return child.resolve()
            lname = child.name.lower()
            if any(kw in lname for kw in keywords):
                try:
                    for grand in child.iterdir():
                        if grand.is_dir() and _is_uemm_dir(grand):
                            return grand.resolve()
                except OSError:
                    continue
    return None


def launch_coop_launcher(mod_dir: Path, extra_args: list[str] | None = None) -> subprocess.Popen[bytes]:
    """Start ``Exanima Co-op.exe`` cleanly as an independent child process.

    Rotulus never patches, wraps, or intercepts ``coop_launcher.dll``,
    ``steamjoin.py``, or ``handoff.py``.
    """
    report = inspect_coop_mod_dir(mod_dir)
    exe_path = report.mod_dir / EXPECTED_LAUNCHER_EXE
    if not report.launcher_exe_present:
        raise FileNotFoundError(f"Co-op launcher executable not found at: {exe_path}")

    cmd = [str(exe_path), *(extra_args or [])]
    return subprocess.Popen(cmd, cwd=str(report.mod_dir))
