"""Deployment, PE marker verification, UEMM coexistence checks, and launcher discovery."""

from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
from dataclasses import dataclass
from pathlib import Path

EXPECTED_UEMM_LAUNCHER = "Exanima Co-op.exe"
ROTULUS_PROXY_EXPORT = "RotulusProxyInfo"


@dataclass(frozen=True, slots=True)
class GameInstallStatus:
    game_dir: Path
    exanima_exe_present: bool
    rotulus_installed: bool
    foreign_opengl32_present: bool
    sdl2_present: bool
    uemm_winmm_present: bool
    uemm_coop_present: bool


def read_pe_export_names(dll_path: Path) -> set[str]:
    """Read PE32+ export names without loading the DLL into the current process."""
    try:
        data = dll_path.read_bytes()
        if len(data) < 0x100 or data[:2] != b"MZ":
            return set()
        pe_off = struct.unpack_from("<I", data, 0x3C)[0]
        if pe_off + 24 >= len(data) or data[pe_off : pe_off + 4] != b"PE\x00\x00":
            return set()
        num_sec = struct.unpack_from("<H", data, pe_off + 6)[0]
        opt_size = struct.unpack_from("<H", data, pe_off + 20)[0]
        opt_off = pe_off + 24
        magic = struct.unpack_from("<H", data, opt_off)[0]
        if magic != 0x20B:
            return set()

        exp_rva, exp_size = struct.unpack_from("<II", data, opt_off + 112)
        if exp_rva == 0 or exp_size == 0:
            return set()

        sec_off = opt_off + opt_size
        sections = [struct.unpack_from("<IIII", data, sec_off + i * 40 + 8) for i in range(num_sec)]

        def _rva_to_off(rva: int) -> int | None:
            for vsize, vrva, rsize, rptr in sections:
                span = max(vsize, rsize)
                if vrva <= rva < vrva + span:
                    return rptr + (rva - vrva)
            return None

        exp_off = _rva_to_off(exp_rva)
        if exp_off is None:
            return set()
        num_names = struct.unpack_from("<I", data, exp_off + 24)[0]
        names_rva = struct.unpack_from("<I", data, exp_off + 32)[0]
        names_off = _rva_to_off(names_rva)
        if names_off is None:
            return set()

        names: set[str] = set()
        for i in range(num_names):
            nrva = struct.unpack_from("<I", data, names_off + i * 4)[0]
            noff = _rva_to_off(nrva)
            if noff is None:
                continue
            end = data.find(b"\x00", noff)
            if end > noff:
                names.add(data[noff:end].decode("ascii", errors="ignore"))
        return names
    except (OSError, struct.error, ValueError):
        return set()


def is_rotulus_proxy_dll(dll_path: Path) -> bool:
    """Return True if *dll_path* is a Rotulus opengl32.dll proxy."""
    if not dll_path.is_file():
        return False
    return ROTULUS_PROXY_EXPORT in read_pe_export_names(dll_path)


def find_dist_game_files(explicit: Path | None = None) -> Path | None:
    """Locate the prebuilt dist/game-files payload directory."""
    candidates: list[Path] = []
    if explicit is not None:
        candidates.append(explicit)

    here = Path(__file__).resolve()
    # Repo layout: <repo>/rotulus/deploy.py -> <repo>/dist/game-files
    candidates.append(here.parent.parent / "dist" / "game-files")
    # Installed Manager layout: <InstallDir>/app/rotulus/deploy.py -> <InstallDir>/game-files
    candidates.append(here.parent.parent.parent / "game-files")
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        candidates.append(Path(local_app) / "Rotulus" / "game-files")

    for cand in candidates:
        if (cand / "opengl32.dll").is_file() and (cand / "mods" / "rotulus" / "rotulus_controller.dll").is_file():
            return cand.resolve()
    return None


def inspect_game_install(game_dir: Path) -> GameInstallStatus:
    """Inspect a Steam/standalone Exanima folder without modifying any file."""
    resolved = game_dir.expanduser().resolve()
    gl_path = resolved / "opengl32.dll"
    gl_exists = gl_path.is_file()
    gl_is_rotulus = is_rotulus_proxy_dll(gl_path) if gl_exists else False
    ctrl_dll = resolved / "mods" / "rotulus" / "rotulus_controller.dll"
    sdl2_dll = resolved / "mods" / "rotulus" / "SDL2.dll"

    uemm_coop = (resolved / "exanima_coop.dll").is_file() or (resolved / "mods" / "exanima-coop").is_dir()
    return GameInstallStatus(
        game_dir=resolved,
        exanima_exe_present=(resolved / "Exanima.exe").is_file(),
        rotulus_installed=gl_is_rotulus and ctrl_dll.is_file(),
        foreign_opengl32_present=gl_exists and not gl_is_rotulus,
        sdl2_present=sdl2_dll.is_file(),
        uemm_winmm_present=(resolved / "winmm.dll").is_file(),
        uemm_coop_present=uemm_coop,
    )


def install_mod(game_dir: Path, source_game_files: Path | None = None) -> GameInstallStatus:
    """Install Rotulus opengl32.dll proxy + mods/rotulus/ into *game_dir* safely."""
    resolved = game_dir.expanduser().resolve()
    if not (resolved / "Exanima.exe").is_file():
        raise FileNotFoundError(f"Exanima.exe not found in: {resolved}")

    src = find_dist_game_files(source_game_files)
    if src is None:
        raise FileNotFoundError("Could not locate Rotulus game-files payload (opengl32.dll + rotulus_controller.dll).")

    status_before = inspect_game_install(resolved)
    if status_before.foreign_opengl32_present:
        raise RuntimeError(
            f"A foreign opengl32.dll (e.g. ReShade) already exists in {resolved}. "
            "Remove or back it up before installing Rotulus."
        )

    shutil.copy2(src / "opengl32.dll", resolved / "opengl32.dll")

    dst_mod = resolved / "mods" / "rotulus"
    dst_mod.mkdir(parents=True, exist_ok=True)
    src_mod = src / "mods" / "rotulus"
    for item in src_mod.iterdir():
        if item.is_file():
            shutil.copy2(item, dst_mod / item.name)

    return inspect_game_install(resolved)


def uninstall_mod(game_dir: Path) -> GameInstallStatus:
    """Remove only Rotulus files from *game_dir*, leaving UEMM and foreign proxies untouched."""
    resolved = game_dir.expanduser().resolve()
    gl_path = resolved / "opengl32.dll"
    if gl_path.is_file() and is_rotulus_proxy_dll(gl_path):
        gl_path.unlink()

    mod_dir = resolved / "mods" / "rotulus"
    if mod_dir.is_dir():
        shutil.rmtree(mod_dir)

    mods_parent = resolved / "mods"
    if mods_parent.is_dir():
        try:
            if not any(mods_parent.iterdir()):
                mods_parent.rmdir()
        except OSError:
            pass

    return inspect_game_install(resolved)


def _is_uemm_dir(path: Path) -> bool:
    try:
        return path.is_dir() and (path / EXPECTED_UEMM_LAUNCHER).is_file()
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
                    if p.name.lower() == EXPECTED_UEMM_LAUNCHER.lower() and _is_uemm_dir(p.parent):
                        return p.parent.resolve()
            except (OSError, json.JSONDecodeError, ValueError):
                pass

    roots: list[Path] = []
    user_home = Path.home()
    for rel in ("Desktop", "Downloads", "Documents", "OneDrive\\Documents", "OneDrive\\Desktop"):
        roots.append(user_home / rel)
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        roots.append(Path(local_app))
    for fixed in (Path("C:/Games"), Path("D:/Games")):
        roots.append(fixed)
    if steam_game_dir is not None:
        roots.append(steam_game_dir.parent)
        roots.append(steam_game_dir.parent.parent)

    keywords = ("exanima", "coop", "co-op", "multiplayer", "uemm", "mpmod")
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
            if any(kw in child.name.lower() for kw in keywords):
                try:
                    for grand in child.iterdir():
                        if grand.is_dir() and _is_uemm_dir(grand):
                            return grand.resolve()
                except OSError:
                    continue
    return None


def launch_coop_launcher(mod_dir: Path) -> subprocess.Popen[bytes]:
    """Start Exanima Co-op.exe cleanly as an independent process."""
    resolved = mod_dir.expanduser().resolve()
    exe_path = resolved / EXPECTED_UEMM_LAUNCHER
    if not exe_path.is_file():
        raise FileNotFoundError(f"Co-op launcher executable not found at: {exe_path}")
    return subprocess.Popen([str(exe_path)], cwd=str(resolved))
