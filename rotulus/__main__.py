"""Command-line interface for Rotulus v2.0 (Exanima Singleplayer + UEMM Co-op)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from rotulus import __version__
from rotulus.deploy import (
    find_uemm_mod_dir,
    inspect_game_install,
    install_mod,
    launch_coop_launcher,
    uninstall_mod,
)
from rotulus.ini_config import ensure_default_ini_config, resolve_ini_path
from rotulus.steam import (
    STEAM_CONTROLLER_CONFIG_URI,
    find_steam_exanima_dir,
    open_steam_uri,
)


def _resolve_game_dir(explicit: str | None) -> Path:
    if explicit and explicit.strip():
        return Path(explicit).expanduser().resolve()
    found = find_steam_exanima_dir()
    if found is None:
        raise FileNotFoundError("Could not auto-detect Steam Exanima folder. Pass --game-dir <path>.")
    return found


def _cmd_gui(args: argparse.Namespace) -> int:
    from rotulus.gui import RotulusManagerApp

    cfg_path = resolve_ini_path(args.config) if args.config else None
    return RotulusManagerApp(config_path=cfg_path).run()


def _cmd_install(args: argparse.Namespace) -> int:
    game_dir = _resolve_game_dir(args.game_dir)
    status = install_mod(game_dir)
    cfg = ensure_default_ini_config(resolve_ini_path())
    print(f"Installed Rotulus into: {status.game_dir}")
    print(f"Config ready at: {cfg}")
    print(f"UEMM winmm.dll present: {status.uemm_winmm_present}")
    return 0


def _cmd_uninstall(args: argparse.Namespace) -> int:
    game_dir = _resolve_game_dir(args.game_dir)
    status = uninstall_mod(game_dir)
    print(f"Uninstalled Rotulus from: {status.game_dir} (UEMM & rotulus.ini preserved)")
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    from rotulus.gui import probe_native_controller

    game_dir = find_steam_exanima_dir() if not args.game_dir else Path(args.game_dir).expanduser().resolve()
    game_status = inspect_game_install(game_dir) if game_dir else None
    uemm_dir = find_uemm_mod_dir(steam_game_dir=game_dir)
    pad_ok, pad_backend = probe_native_controller(0, 0)
    payload = {
        "version": __version__,
        "config_path": str(resolve_ini_path()),
        "controller_connected": pad_ok,
        "controller_backend": pad_backend,
        "steam_game": None
        if game_status is None
        else {
            "game_dir": str(game_status.game_dir),
            "rotulus_installed": game_status.rotulus_installed,
            "foreign_opengl32_present": game_status.foreign_opengl32_present,
            "sdl2_present": game_status.sdl2_present,
            "uemm_winmm_present": game_status.uemm_winmm_present,
            "uemm_coop_present": game_status.uemm_coop_present,
        },
        "uemm_launcher_dir": str(uemm_dir) if uemm_dir else None,
    }
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        for k, v in payload.items():
            print(f"{k}: {v}")
    return 0


def _cmd_launch_coop(args: argparse.Namespace) -> int:
    mod_dir = Path(args.mod_dir).expanduser().resolve() if args.mod_dir else find_uemm_mod_dir()
    if mod_dir is None:
        raise FileNotFoundError("Could not find Exanima Co-op.exe. Pass --mod-dir <path>.")
    proc = launch_coop_launcher(mod_dir)
    print(f"Launched Exanima Co-op.exe (pid={proc.pid})")
    return 0


def _cmd_steam_controller(_args: argparse.Namespace) -> int:
    open_steam_uri(STEAM_CONTROLLER_CONFIG_URI)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rotulus",
        description="Rotulus v2.0 — Self-supporting native controller mod & Manager for Exanima + UEMM.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gui = sub.add_parser("gui", help="Open the Steam-style Rotulus Manager GUI.")
    p_gui.add_argument("--config", type=str, default=None, help="Optional rotulus.ini path.")
    p_gui.set_defaults(func=_cmd_gui)

    p_inst = sub.add_parser("install", help="Install opengl32.dll + mods/rotulus into Exanima.")
    p_inst.add_argument("--game-dir", type=str, default=None, help="Exanima install directory (auto-detected if omitted).")
    p_inst.set_defaults(func=_cmd_install)

    p_un = sub.add_parser("uninstall", help="Remove Rotulus mod files from Exanima (preserves UEMM & config).")
    p_un.add_argument("--game-dir", type=str, default=None, help="Exanima install directory (auto-detected if omitted).")
    p_un.set_defaults(func=_cmd_uninstall)

    p_st = sub.add_parser("status", help="Inspect game install, UEMM coexistence, and connected controller.")
    p_st.add_argument("--game-dir", type=str, default=None)
    p_st.add_argument("--json", action="store_true")
    p_st.set_defaults(func=_cmd_status)

    p_coop = sub.add_parser("launch-coop", help="Launch Exanima Co-op.exe (UEMM).")
    p_coop.add_argument("--mod-dir", type=str, default=None)
    p_coop.set_defaults(func=_cmd_launch_coop)

    p_steam = sub.add_parser("steam-controller", help="Open Steam Controller Config for Exanima.")
    p_steam.set_defaults(func=_cmd_steam_controller)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (FileNotFoundError, RuntimeError, OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
