"""Command-line interface for Rotulus Exanima co-op controller support."""

from __future__ import annotations

import argparse
import json
import logging
import signal
import subprocess
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from rotulus import __version__
from rotulus.backends import RecordingDispatcher, create_backend
from rotulus.backends.win32_dispatch import Win32SendInputDispatcher
from rotulus.config import ConfigValidationError, ControllerConfig, ensure_default_config, load_config
from rotulus.dedup import DeduplicationGuard
from rotulus.focus import Win32WindowProbe
from rotulus.launcher_bridge import inspect_coop_mod_dir, launch_coop_launcher, resolve_mod_dir
from rotulus.paths import resolve_config_path, resolve_log_path
from rotulus.scheduler import RotulusEngine
from rotulus.single_instance import DEFAULT_MUTEX_NAME, SingleInstanceGuard, is_another_instance_running
from rotulus.steam import (
    build_steam_launch_option,
    disable_autostart,
    enable_autostart,
    find_steam_exanima_dir,
    get_startup_shortcut_path,
    inspect_steam_game_dir,
    is_autostart_enabled,
)
from rotulus.types import GamepadState


def _configure_logging(level_name: str, log_path: Path | None, max_bytes: int) -> None:
    level = getattr(logging, level_name.upper(), logging.INFO)
    handlers: list[logging.Handler] = []
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler(sys.stderr))
    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(RotatingFileHandler(log_path, maxBytes=max_bytes, backupCount=3, encoding="utf-8"))
    if not handlers:
        handlers.append(logging.NullHandler())
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers,
        force=True,
    )


def _install_stop_signals(stop_event: threading.Event) -> None:
    def _handle_signal(_signum: int, _frame: object) -> None:
        stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _handle_signal)
        except ValueError:
            pass


def _load_or_default_config(config_arg: str | None) -> tuple[Path, ControllerConfig]:
    cfg_path = resolve_config_path(config_arg)
    if cfg_path.is_file():
        return cfg_path, load_config(cfg_path)
    return cfg_path, ControllerConfig()


def _run_sidecar_loop(
    config_arg: str | None,
    backend_override: str | None,
    dry_run: bool,
    max_seconds: float | None,
    stop_event: threading.Event | None = None,
    mutex_name: str = DEFAULT_MUTEX_NAME,
) -> int:
    cfg_path = resolve_config_path(config_arg)
    ensure_default_config(cfg_path, force=False)
    cfg = load_config(cfg_path)
    if backend_override:
        cfg.backend.driver = backend_override

    log_path = resolve_log_path(cfg_path) if cfg.logging.file_enabled else None
    _configure_logging(cfg.logging.level, log_path, cfg.logging.max_bytes)
    log = logging.getLogger("rotulus")

    use_mutex = (not dry_run) or (mutex_name != DEFAULT_MUTEX_NAME)
    guard = SingleInstanceGuard(mutex_name) if use_mutex else None
    if guard is not None and not guard.acquire():
        log.info("Another Rotulus sidecar instance is already running; exiting cleanly.")
        return 0

    try:
        if cfg.coop_safety.verify_mod_payload_untouched and cfg.coop_safety.mod_dir:
            rep = inspect_coop_mod_dir(Path(cfg.coop_safety.mod_dir))
            log.info("Co-op mod payload check: valid=%s hashes=%s", rep.is_valid_layout, rep.payload_sha256)

        backend = create_backend(cfg.backend)
        dispatcher = RecordingDispatcher() if dry_run else Win32SendInputDispatcher(use_scancodes=cfg.combat.use_scancodes)
        probe = Win32WindowProbe()

        engine = RotulusEngine(cfg=cfg, backend=backend, dispatcher=dispatcher, probe=probe)
        active_stop = stop_event if stop_event is not None else threading.Event()
        _install_stop_signals(active_stop)

        log.info(
            "Rotulus started (backend=%s, dry_run=%s, config=%s, tick=%dHz)",
            backend.name,
            dry_run,
            cfg_path,
            cfg.timing.tick_rate_hz,
        )
        engine.run_forever(stop_event=active_stop, max_seconds=max_seconds)
        log.info("Rotulus stopped cleanly.")
        return 0
    finally:
        if guard is not None:
            guard.release()


def _cmd_init_config(args: argparse.Namespace) -> int:
    cfg_path = resolve_config_path(args.config)
    written = ensure_default_config(cfg_path, force=args.force)
    print(f"Configuration ready at: {written}")
    return 0


def _cmd_validate_config(args: argparse.Namespace) -> int:
    cfg_path = resolve_config_path(args.path)
    if not cfg_path.is_file():
        print(f"Configuration file not found: {cfg_path}", file=sys.stderr)
        return 2
    cfg = load_config(cfg_path)
    print(
        f"Valid Rotulus configuration ({cfg_path}): "
        f"backend={cfg.backend.driver}, tick={cfg.timing.tick_rate_hz}Hz, "
        f"target={cfg.target.process_names}, dedup={cfg.deduplication.mode}"
    )
    return 0


def _cmd_diagnose(args: argparse.Namespace) -> int:
    cfg_path, cfg = _load_or_default_config(args.config)

    backend = create_backend(cfg.backend)
    try:
        gp_state: GamepadState = backend.poll(cfg.backend.controller_index, now_ns=1)
    finally:
        backend.close()

    running_procs: set[str] = set()
    fg_info = None
    if sys.platform == "win32":
        probe = Win32WindowProbe()
        running_procs = probe.get_running_process_names()
        fg = probe.get_foreground_window()
        if fg is not None:
            fg_info = {
                "process_name": fg.process_name,
                "title": fg.title,
                "client_rect": list(fg.client_rect),
                "cursor_clipped": fg.cursor_clipped,
            }

    dedup = DeduplicationGuard(cfg.deduplication)
    steam_detected, remappers = dedup.detect_environment(running_procs)

    mod_report = None
    mod_dir = resolve_mod_dir(args.mod_dir, cfg.coop_safety.mod_dir)
    if mod_dir is not None:
        rep = inspect_coop_mod_dir(mod_dir)
        mod_report = {
            "mod_dir": str(rep.mod_dir),
            "is_valid_layout": rep.is_valid_layout,
            "steamjoin_present": rep.steamjoin_present,
            "handoff_present": rep.handoff_present,
            "payload_sha256": rep.payload_sha256,
        }

    steam_game_report = None
    steam_dir = find_steam_exanima_dir()
    if steam_dir is not None:
        srep = inspect_steam_game_dir(steam_dir)
        steam_game_report = {
            "game_dir": str(srep.game_dir),
            "exanima_exe_present": srep.exanima_exe_present,
            "uemm_winmm_installed": srep.uemm_winmm_installed,
            "uemm_coop_dll_installed": srep.uemm_coop_dll_installed,
            "uemm_active": srep.uemm_active,
        }

    payload = {
        "config_path": str(cfg_path),
        "config_exists": cfg_path.is_file(),
        "backend": gp_state.backend_name,
        "controller_connected": gp_state.connected,
        "target_processes": cfg.target.process_names,
        "excluded_processes": cfg.target.excluded_process_names,
        "steam_input_detected": steam_detected,
        "detected_remappers": list(remappers),
        "exanima_running": any(p.lower() == "exanima.exe" for p in running_procs),
        "coop_launcher_running": any(p.lower() == "exanima co-op.exe" for p in running_procs),
        "foreground_window": fg_info,
        "mod_layout": mod_report,
        "steam_game": steam_game_report,
        "steam_launch_option": build_steam_launch_option(),
        "autostart_enabled": is_autostart_enabled(),
        "another_instance_running": is_another_instance_running(),
    }

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        for key, value in payload.items():
            print(f"{key}: {value}")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    return _run_sidecar_loop(
        config_arg=args.config,
        backend_override=args.backend,
        dry_run=args.dry_run,
        max_seconds=args.max_seconds,
    )


def _cmd_wrap(args: argparse.Namespace) -> int:
    cmd = list(args.command_args)
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        print("Usage: rotulus wrap -- <command> [args...]", file=sys.stderr)
        return 2

    exe_path = Path(cmd[0])
    cwd = str(exe_path.resolve().parent) if exe_path.is_file() else None
    proc = subprocess.Popen(cmd, cwd=cwd)

    stop_event = threading.Event()

    def _wait_for_child() -> None:
        proc.wait()
        stop_event.set()

    waiter = threading.Thread(target=_wait_for_child, name="rotulus-wrap-waiter", daemon=True)
    waiter.start()

    try:
        _run_sidecar_loop(
            config_arg=args.config,
            backend_override=args.backend,
            dry_run=args.dry_run,
            max_seconds=None,
            stop_event=stop_event,
            mutex_name=args.mutex_name or DEFAULT_MUTEX_NAME,
        )
    except Exception as exc:
        # Never block or abort the wrapped game process if Rotulus config/init fails.
        if sys.stderr is not None:
            print(f"Rotulus sidecar warning (game continues running): {exc}", file=sys.stderr)

    return int(proc.wait())


def _cmd_steam_launch_option(_args: argparse.Namespace) -> int:
    print(build_steam_launch_option())
    return 0


def _cmd_gui(args: argparse.Namespace) -> int:
    from rotulus.gui import RotulusHubApp

    cfg_path = resolve_config_path(args.config) if args.config else None
    return RotulusHubApp(config_path=cfg_path).run()


def _cmd_autostart(args: argparse.Namespace) -> int:
    if args.autostart_action == "enable":
        path = enable_autostart(config_path=args.config)
        print(f"Enabled background auto-start shortcut: {path}")
        return 0
    if args.autostart_action == "disable":
        removed = disable_autostart()
        if removed:
            print("Disabled background auto-start shortcut.")
        else:
            print("Background auto-start was not enabled.")
        return 0
    path = get_startup_shortcut_path()
    if is_autostart_enabled():
        print(f"enabled ({path})")
    else:
        print("disabled")
    return 0


def _cmd_launch_coop(args: argparse.Namespace) -> int:
    _, cfg = _load_or_default_config(args.config)

    mod_dir = resolve_mod_dir(args.mod_dir, cfg.coop_safety.mod_dir)
    if mod_dir is None:
        print(
            "Error: --mod-dir is required unless coop_safety.mod_dir is set in your Rotulus config.toml.",
            file=sys.stderr,
        )
        return 2

    proc = launch_coop_launcher(mod_dir)
    print(f"Launched Exanima Co-op.exe (pid={proc.pid})")
    if args.start_sidecar:
        stop_event = threading.Event()
        if args.exit_when_done:
            probe = Win32WindowProbe() if sys.platform == "win32" else None

            def _watch_coop_session() -> None:
                seen_exanima = False
                proc_exited_at: float | None = None
                while not stop_event.is_set():
                    exanima_alive = False
                    if probe is not None:
                        exanima_alive = any(p.lower() == "exanima.exe" for p in probe.get_running_process_names())
                    if exanima_alive:
                        seen_exanima = True
                    if proc.poll() is not None:
                        if proc_exited_at is None:
                            proc_exited_at = time.monotonic()
                        if not exanima_alive and (seen_exanima or (time.monotonic() - proc_exited_at) >= 5.0):
                            stop_event.set()
                            return
                    stop_event.wait(0.5)

            watcher = threading.Thread(target=_watch_coop_session, name="rotulus-coop-watcher", daemon=True)
            watcher.start()

        return _run_sidecar_loop(
            config_arg=args.config,
            backend_override=None,
            dry_run=False,
            max_seconds=None,
            stop_event=stop_event,
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rotulus",
        description="Out-of-process controller support for Exanima and UnofficialExanimaMPMod.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init-config", help="Write default update-safe config to %%APPDATA%%\\ExanimaCoop\\controller.")
    p_init.add_argument("--config", type=str, default=None, help="Explicit config path.")
    p_init.add_argument("--force", action="store_true", help="Overwrite existing configuration file.")
    p_init.set_defaults(func=_cmd_init_config)

    p_val = sub.add_parser("validate-config", help="Validate a TOML or JSON controller configuration file.")
    p_val.add_argument("path", nargs="?", default=None, help="Path to config file (defaults to resolved user path).")
    p_val.set_defaults(func=_cmd_validate_config)

    p_diag = sub.add_parser("diagnose", help="Inspect controller backend, focus, Steam Input, and mod layout.")
    p_diag.add_argument("--config", type=str, default=None, help="Optional config path.")
    p_diag.add_argument("--mod-dir", type=str, default=None, help="Optional path to UnofficialExanimaMPMod folder.")
    p_diag.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    p_diag.set_defaults(func=_cmd_diagnose)

    p_run = sub.add_parser("run", help="Run the Rotulus controller sidecar loop.")
    p_run.add_argument("--config", type=str, default=None, help="Explicit config path.")
    p_run.add_argument("--backend", choices=("auto", "xinput", "sdl2", "winmm", "noop"), default=None)
    p_run.add_argument("--dry-run", action="store_true", help="Use RecordingDispatcher instead of Win32 SendInput.")
    p_run.add_argument("--max-seconds", type=float, default=None, help="Optional max runtime before clean exit.")
    p_run.set_defaults(func=_cmd_run)

    p_wrap = sub.add_parser("wrap", help="Launch a game command (e.g. Steam %%command%%) with Rotulus active until it exits.")
    p_wrap.add_argument("--config", type=str, default=None, help="Explicit config path.")
    p_wrap.add_argument("--backend", choices=("auto", "xinput", "sdl2", "winmm", "noop"), default=None)
    p_wrap.add_argument("--dry-run", action="store_true", help="Use RecordingDispatcher instead of Win32 SendInput.")
    p_wrap.add_argument("--mutex-name", type=str, default=None, help=argparse.SUPPRESS)
    p_wrap.add_argument("command_args", nargs=argparse.REMAINDER, help="Wrapped command and arguments (prefix with --).")
    p_wrap.set_defaults(func=_cmd_wrap)

    p_steam = sub.add_parser("steam-launch-option", help="Print the ready-to-paste Steam Launch Option for Exanima.")
    p_steam.set_defaults(func=_cmd_steam_launch_option)

    p_auto = sub.add_parser("autostart", help="Manage silent background auto-start on Windows sign-in.")
    auto_sub = p_auto.add_subparsers(dest="autostart_action", required=True)
    p_auto_en = auto_sub.add_parser("enable", help="Enable background auto-start on Windows sign-in.")
    p_auto_en.add_argument("--config", type=str, default=None, help="Optional explicit config path.")
    p_auto_en.set_defaults(func=_cmd_autostart)
    p_auto_dis = auto_sub.add_parser("disable", help="Disable background auto-start.")
    p_auto_dis.set_defaults(func=_cmd_autostart)
    p_auto_st = auto_sub.add_parser("status", help="Show whether background auto-start is enabled.")
    p_auto_st.set_defaults(func=_cmd_autostart)

    p_launch = sub.add_parser("launch-coop", help="Launch Exanima Co-op.exe independently without hooking.")
    p_launch.add_argument("--mod-dir", default=None, help="Path to directory containing Exanima Co-op.exe (or set coop_safety.mod_dir in config).")
    p_launch.add_argument("--config", type=str, default=None, help="Optional config path.")
    p_launch.add_argument("--start-sidecar", action="store_true", help="Also run Rotulus sidecar after launching.")
    p_launch.add_argument("--exit-when-done", action="store_true", help="Stop the sidecar automatically after the co-op session exits.")
    p_launch.set_defaults(func=_cmd_launch_coop)

    p_gui = sub.add_parser("gui", help="Launch the Steam-style Rotulus Hub GUI (Singleplayer, Co-op, Settings & Updater).")
    p_gui.add_argument("--config", type=str, default=None, help="Optional explicit config path.")
    p_gui.set_defaults(func=_cmd_gui)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except ConfigValidationError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (FileNotFoundError, RuntimeError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
