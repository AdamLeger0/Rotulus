"""Command-line interface for Rotulus Exanima co-op controller support."""

from __future__ import annotations

import argparse
import json
import logging
import signal
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

from rotulus import __version__
from rotulus.backends import RecordingDispatcher, create_backend
from rotulus.backends.win32_dispatch import Win32SendInputDispatcher
from rotulus.config import ConfigValidationError, ensure_default_config, load_config
from rotulus.dedup import DeduplicationGuard
from rotulus.focus import Win32WindowProbe
from rotulus.launcher_bridge import inspect_coop_mod_dir, launch_coop_launcher
from rotulus.paths import resolve_config_path, resolve_log_path
from rotulus.scheduler import RotulusEngine
from rotulus.types import GamepadState


def _configure_logging(level_name: str, log_path: Path | None, max_bytes: int) -> None:
    level = getattr(logging, level_name.upper(), logging.INFO)
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(RotatingFileHandler(log_path, maxBytes=max_bytes, backupCount=3, encoding="utf-8"))
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers,
        force=True,
    )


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
    cfg_path = resolve_config_path(args.config)
    if cfg_path.is_file():
        cfg = load_config(cfg_path)
    else:
        from rotulus.config import ControllerConfig

        cfg = ControllerConfig()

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
    mod_dir_str = args.mod_dir or cfg.coop_safety.mod_dir
    if mod_dir_str:
        rep = inspect_coop_mod_dir(Path(mod_dir_str))
        mod_report = {
            "mod_dir": str(rep.mod_dir),
            "is_valid_layout": rep.is_valid_layout,
            "steamjoin_present": rep.steamjoin_present,
            "handoff_present": rep.handoff_present,
            "payload_sha256": rep.payload_sha256,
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
    }

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        for key, value in payload.items():
            print(f"{key}: {value}")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    cfg_path = resolve_config_path(args.config)
    ensure_default_config(cfg_path, force=False)
    cfg = load_config(cfg_path)
    if args.backend:
        cfg.backend.driver = args.backend

    log_path = resolve_log_path(cfg_path) if cfg.logging.file_enabled else None
    _configure_logging(cfg.logging.level, log_path, cfg.logging.max_bytes)
    log = logging.getLogger("rotulus")

    if cfg.coop_safety.verify_mod_payload_untouched and cfg.coop_safety.mod_dir:
        rep = inspect_coop_mod_dir(Path(cfg.coop_safety.mod_dir))
        log.info("Co-op mod payload check: valid=%s hashes=%s", rep.is_valid_layout, rep.payload_sha256)

    backend = create_backend(cfg.backend)
    dispatcher = RecordingDispatcher() if args.dry_run else Win32SendInputDispatcher(use_scancodes=cfg.combat.use_scancodes)
    probe = Win32WindowProbe()

    engine = RotulusEngine(cfg=cfg, backend=backend, dispatcher=dispatcher, probe=probe)
    stop_event = threading.Event()

    def _handle_signal(_signum: int, _frame: object) -> None:
        stop_event.set()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    log.info(
        "Rotulus started (backend=%s, dry_run=%s, config=%s, tick=%dHz)",
        backend.name,
        args.dry_run,
        cfg_path,
        cfg.timing.tick_rate_hz,
    )
    engine.run_forever(stop_event=stop_event, max_seconds=args.max_seconds)
    log.info("Rotulus stopped cleanly.")
    return 0


def _cmd_launch_coop(args: argparse.Namespace) -> int:
    mod_dir = Path(args.mod_dir)
    proc = launch_coop_launcher(mod_dir)
    print(f"Launched Exanima Co-op.exe (pid={proc.pid})")
    if args.start_sidecar:
        run_args = argparse.Namespace(
            config=args.config,
            backend=None,
            dry_run=False,
            max_seconds=None,
        )
        return _cmd_run(run_args)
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
    p_run.add_argument("--backend", choices=("auto", "xinput", "sdl2", "noop"), default=None)
    p_run.add_argument("--dry-run", action="store_true", help="Use RecordingDispatcher instead of Win32 SendInput.")
    p_run.add_argument("--max-seconds", type=float, default=None, help="Optional max runtime before clean exit.")
    p_run.set_defaults(func=_cmd_run)

    p_launch = sub.add_parser("launch-coop", help="Launch Exanima Co-op.exe independently without hooking.")
    p_launch.add_argument("--mod-dir", required=True, help="Path to directory containing Exanima Co-op.exe.")
    p_launch.add_argument("--config", type=str, default=None, help="Optional config path.")
    p_launch.add_argument("--start-sidecar", action="store_true", help="Also run Rotulus sidecar after launching.")
    p_launch.set_defaults(func=_cmd_launch_coop)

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
