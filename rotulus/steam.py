"""Read-only Steam library discovery, launch option builder, and autostart helpers."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import webbrowser
from dataclasses import asdict, dataclass
from pathlib import Path

EXANIMA_STEAM_APP_ID = "362490"
STEAM_RUN_EXANIMA_URI = "steam://rungameid/362490"
STEAM_CONTROLLER_CONFIG_URI = "steam://controllerconfig/362490"
STEAM_GLOBAL_CONTROLLER_SETTINGS_URI = "steam://open/settings/controller"
STEAM_EXANIMA_PROPERTIES_URI = "steam://gameproperties/362490"
STARTUP_SHORTCUT_NAME = "Rotulus Background Sidecar.lnk"

_MODERN_LIBRARY_PATH_RE = re.compile(r'"path"\s+"([^"]+)"', re.IGNORECASE)
_LEGACY_LIBRARY_PATH_RE = re.compile(r'"(\d+)"\s+"([A-Za-z]:[^"]+)"')


@dataclass(frozen=True, slots=True)
class SteamGameReport:
    """Read-only status of a Steam Exanima installation directory."""

    game_dir: Path
    exanima_exe_present: bool
    uemm_winmm_installed: bool
    uemm_coop_dll_installed: bool

    @property
    def uemm_active(self) -> bool:
        return self.uemm_winmm_installed and self.uemm_coop_dll_installed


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


def inspect_steam_game_dir(game_dir: Path) -> SteamGameReport:
    """Inspect a Steam Exanima directory for Exanima.exe and UEMM DLLs (read-only)."""
    resolved = game_dir.expanduser().resolve()
    return SteamGameReport(
        game_dir=resolved,
        exanima_exe_present=(resolved / "Exanima.exe").is_file(),
        uemm_winmm_installed=(resolved / "winmm.dll").is_file(),
        uemm_coop_dll_installed=(resolved / "exanima_coop.dll").is_file(),
    )


def resolve_windowless_python(python_exe: Path | None = None) -> Path:
    """Return sibling pythonw.exe when available so Steam/Startup launches have no console."""
    resolved = Path(python_exe or sys.executable).resolve()
    if resolved.name.lower() == "python.exe":
        sibling = resolved.with_name("pythonw.exe")
        if sibling.is_file():
            return sibling
    return resolved


def find_installed_cli_script() -> Path | None:
    """Locate rotulus_cli.py from an installer installation if present."""
    candidates: list[Path] = [
        Path(__file__).resolve().parent.parent.parent / "bin" / "rotulus_cli.py",
    ]
    localappdata = os.environ.get("LOCALAPPDATA", "").strip()
    if localappdata:
        candidates.append(Path(localappdata) / "Rotulus" / "bin" / "rotulus_cli.py")

    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    return None


def build_steam_launch_option(python_exe: Path | None = None, cli_script: Path | None = None) -> str:
    """Build the ready-to-paste Steam Launch Option string for Exanima."""
    pyw = resolve_windowless_python(python_exe)
    script = cli_script if cli_script is not None else find_installed_cli_script()
    if script is not None:
        return f'"{pyw}" "{script}" wrap -- %command%'
    return f'"{pyw}" -m rotulus wrap -- %command%'


def get_startup_shortcut_path(appdata: str | None = None) -> Path:
    """Return the per-user Windows Startup shortcut path for Rotulus."""
    base = appdata if appdata is not None else os.environ.get("APPDATA", "")
    if base.strip():
        return Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / STARTUP_SHORTCUT_NAME
    return Path.home() / "AppData" / "Roaming" / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / STARTUP_SHORTCUT_NAME


def is_autostart_enabled(appdata: str | None = None) -> bool:
    """Return True if the Rotulus Startup shortcut exists."""
    return get_startup_shortcut_path(appdata=appdata).is_file()


def enable_autostart(
    python_exe: Path | None = None,
    cli_script: Path | None = None,
    config_path: str | None = None,
    appdata: str | None = None,
) -> Path:
    """Create the per-user Windows Startup shortcut to run Rotulus silently in the background."""
    if sys.platform != "win32":
        raise RuntimeError("Windows Startup shortcuts are only supported on Windows.")

    shortcut_path = get_startup_shortcut_path(appdata=appdata)
    shortcut_path.parent.mkdir(parents=True, exist_ok=True)

    pyw = resolve_windowless_python(python_exe)
    script = cli_script if cli_script is not None else find_installed_cli_script()

    arg_parts: list[str] = [f'"{script}"', "run"] if script is not None else ["-m", "rotulus", "run"]
    if config_path:
        arg_parts.extend(["--config", f'"{config_path}"'])
    arguments = " ".join(arg_parts)

    def _ps_quote(val: str) -> str:
        return "'" + val.replace("'", "''") + "'"

    ps_script = (
        "$sh = New-Object -ComObject WScript.Shell; "
        f"$lnk = $sh.CreateShortcut({_ps_quote(str(shortcut_path))}); "
        f"$lnk.TargetPath = {_ps_quote(str(pyw))}; "
        f"$lnk.Arguments = {_ps_quote(arguments)}; "
        f"$lnk.WorkingDirectory = {_ps_quote(str(pyw.parent))}; "
        "$lnk.WindowStyle = 7; "
        "$lnk.Description = 'Rotulus controller sidecar (background)'; "
        "$lnk.Save()"
    )
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Failed to create Startup shortcut: {proc.stderr.strip() or proc.stdout.strip()}")
    return shortcut_path


def disable_autostart(appdata: str | None = None) -> bool:
    """Remove the per-user Windows Startup shortcut if present."""
    shortcut_path = get_startup_shortcut_path(appdata=appdata)
    if shortcut_path.is_file():
        shortcut_path.unlink()
        return True
    return False
