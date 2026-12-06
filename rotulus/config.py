"""Typed configuration dataclasses, TOML/JSON loading, and strict validation."""

from __future__ import annotations

import json
import os
import tomllib
from dataclasses import asdict, dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

from rotulus.paths import is_unsafe_mod_payload_path
from rotulus.types import parse_binding_expr

VK_NAME_MAP: dict[str, int] = {
    **{chr(code): code for code in range(ord("A"), ord("Z") + 1)},
    **{str(d): ord(str(d)) for d in range(10)},
    **{f"F{i}": 0x6F + i for i in range(1, 13)},
    "TAB": 0x09,
    "RETURN": 0x0D,
    "ENTER": 0x0D,
    "ESCAPE": 0x1B,
    "ESC": 0x1B,
    "SPACE": 0x20,
    "BACKSPACE": 0x08,
    "SHIFT": 0x10,
    "LSHIFT": 0xA0,
    "RSHIFT": 0xA1,
    "CONTROL": 0x11,
    "LCONTROL": 0xA2,
    "RCONTROL": 0xA3,
    "ALT": 0x12,
    "LMENU": 0xA4,
    "RMENU": 0xA5,
    "LEFT": 0x25,
    "UP": 0x26,
    "RIGHT": 0x27,
    "DOWN": 0x28,
    "INSERT": 0x2D,
    "DELETE": 0x2E,
    "HOME": 0x24,
    "END": 0x23,
    "PRIOR": 0x21,
    "NEXT": 0x22,
}

EXTENDED_VKS: frozenset[int] = frozenset(
    {
        0x21,  # PRIOR
        0x22,  # NEXT
        0x23,  # END
        0x24,  # HOME
        0x25,  # LEFT
        0x26,  # UP
        0x27,  # RIGHT
        0x28,  # DOWN
        0x2D,  # INSERT
        0x2E,  # DELETE
        0xA3,  # RCONTROL
        0xA5,  # RMENU
    }
)


class ConfigValidationError(ValueError):
    """Raised when configuration values fail schema or semantic validation."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__("Configuration validation failed:\n- " + "\n- ".join(errors))


@dataclass(slots=True)
class BackendConfig:
    driver: str = "auto"
    controller_index: int = 0
    sdl2_dll_path: str = ""
    poll_reconnect_ms: int = 750


@dataclass(slots=True)
class TargetConfig:
    process_names: list[str] = field(default_factory=lambda: ["Exanima.exe"])
    excluded_process_names: list[str] = field(
        default_factory=lambda: [
            "Exanima Co-op.exe",
            "python.exe",
            "pythonw.exe",
            "GameOverlayUI.exe",
        ]
    )
    attach_delay_ms: int = 750


@dataclass(slots=True)
class TimingConfig:
    tick_rate_hz: int = 120
    idle_poll_hz: int = 10
    max_catchup_ticks: int = 2
    high_res_timer: bool = True


@dataclass(slots=True)
class StickProfile:
    inner_deadzone: float = 0.15
    outer_deadzone: float = 0.95
    curve: str = "power"
    exponent: float = 1.4
    smoothing_mode: str = "ema"
    smoothing_alpha: float = 0.65
    one_euro_min_cutoff: float = 4.0
    one_euro_beta: float = 0.05
    invert_x: bool = False
    invert_y: bool = False


@dataclass(slots=True)
class SticksConfig:
    left: StickProfile = field(
        default_factory=lambda: StickProfile(
            inner_deadzone=0.16,
            outer_deadzone=0.94,
            curve="power",
            exponent=1.4,
            smoothing_mode="ema",
            smoothing_alpha=0.65,
            one_euro_min_cutoff=4.0,
            one_euro_beta=0.05,
        )
    )
    right: StickProfile = field(
        default_factory=lambda: StickProfile(
            inner_deadzone=0.12,
            outer_deadzone=0.95,
            curve="s_curve",
            exponent=1.7,
            smoothing_mode="one_euro",
            smoothing_alpha=0.55,
            one_euro_min_cutoff=3.2,
            one_euro_beta=0.08,
        )
    )


@dataclass(slots=True)
class TriggerProfile:
    press_threshold: float = 0.25
    release_threshold: float = 0.12


@dataclass(slots=True)
class TriggersConfig:
    left: TriggerProfile = field(default_factory=lambda: TriggerProfile(0.28, 0.15))
    right: TriggerProfile = field(default_factory=lambda: TriggerProfile(0.25, 0.12))


@dataclass(slots=True)
class MovementConfig:
    mode: str = "wasd_8way"
    sector_hysteresis_deg: float = 6.0
    engage_threshold: float = 0.20
    sprint_threshold: float = 0.85
    walk_radius_px: int = 95
    run_radius_px: int = 240


@dataclass(slots=True)
class CursorConfig:
    combat_mode: str = "orbital_tether"
    dispatch_mode: str = "relative_servo"
    orbit_radius_x_px: int = 190
    orbit_radius_y_px: int = 150
    center_offset_x_px: int = 0
    center_offset_y_px: int = -24
    servo_gain: float = 0.55
    servo_max_step_px: int = 36
    free_speed_px_per_sec: float = 950.0
    ui_speed_px_per_sec: float = 780.0
    client_margin_px: int = 12


@dataclass(slots=True)
class CombatConfig:
    overhead_tap_ms: int = 45
    overhead_gap_ms: int = 45
    thrust_alt_lead_ms: int = 20
    camera_orbit_speed_px_per_sec: float = 720.0
    crouch_toggle: bool = False
    use_scancodes: bool = True


@dataclass(slots=True)
class GameplayBindings:
    swing: str = "RT"
    move_to_cursor: str = "LT"
    overhead_strike: str = "RB"
    thrust_strike: str = "LB"
    toggle_combat: str = "Y"
    crouch: str = "B"
    inventory: str = "BACK"
    center_camera: str = "RIGHT_THUMB"
    camera_orbit_hold: str = "LEFT_THUMB"
    interact: str = "A"
    pause_menu: str = "START"
    quick_slot_1: str = "DPAD_LEFT"
    quick_slot_2: str = "DPAD_RIGHT"
    suspend_chord: str = "BACK+START"


@dataclass(slots=True)
class UiBindings:
    left_click: str = "A"
    right_click: str = "X"
    back: str = "B"
    scroll_up: str = "LB"
    scroll_down: str = "RB"
    exit_ui_mode: str = "BACK"


@dataclass(slots=True)
class KeyBindings:
    move_up: str = "W"
    move_left: str = "A"
    move_down: str = "S"
    move_right: str = "D"
    toggle_combat: str = "TAB"
    crouch: str = "X"
    inventory: str = "I"
    center_camera: str = "V"
    thrust_modifier: str = "LMENU"
    pause: str = "ESCAPE"
    quick_slot_1: str = "1"
    quick_slot_2: str = "2"
    chat_open: list[str] = field(default_factory=lambda: ["RETURN", "T"])
    chat_close: list[str] = field(default_factory=lambda: ["RETURN", "ESCAPE"])


@dataclass(slots=True)
class BindingsConfig:
    gameplay: GameplayBindings = field(default_factory=GameplayBindings)
    ui: UiBindings = field(default_factory=UiBindings)
    keys: KeyBindings = field(default_factory=KeyBindings)


@dataclass(slots=True)
class FocusConfig:
    require_foreground: bool = True
    suspend_on_chat_keys: bool = True
    auto_ui_mode_on_inventory: bool = True
    auto_ui_mode_on_unclipped_cursor: bool = False
    chat_open_keys: list[str] = field(default_factory=lambda: ["RETURN", "T"])
    chat_close_keys: list[str] = field(default_factory=lambda: ["RETURN", "ESCAPE"])
    release_all_on_focus_loss: bool = True


@dataclass(slots=True)
class OwnedChannelsConfig:
    movement: bool = True
    cursor: bool = True
    combat: bool = True
    camera: bool = True
    ui: bool = True


@dataclass(slots=True)
class DeduplicationConfig:
    mode: str = "auto"
    correlation_window_ms: int = 45
    conflict_threshold: int = 3
    conflict_decay_s: float = 2.0
    known_remappers: list[str] = field(
        default_factory=lambda: ["DS4Windows.exe", "reWASD.exe", "JoyToKey.exe", "antimicrox.exe"]
    )
    owned_channels: OwnedChannelsConfig = field(default_factory=OwnedChannelsConfig)


@dataclass(slots=True)
class CoopSafetyConfig:
    never_modify_game_files: bool = True
    verify_mod_payload_untouched: bool = True
    mod_dir: str = ""


@dataclass(slots=True)
class LoggingConfig:
    level: str = "INFO"
    file_enabled: bool = True
    max_bytes: int = 2097152


@dataclass(slots=True)
class ControllerConfig:
    schema_version: int = 1
    backend: BackendConfig = field(default_factory=BackendConfig)
    target: TargetConfig = field(default_factory=TargetConfig)
    timing: TimingConfig = field(default_factory=TimingConfig)
    sticks: SticksConfig = field(default_factory=SticksConfig)
    triggers: TriggersConfig = field(default_factory=TriggersConfig)
    movement: MovementConfig = field(default_factory=MovementConfig)
    cursor: CursorConfig = field(default_factory=CursorConfig)
    combat: CombatConfig = field(default_factory=CombatConfig)
    bindings: BindingsConfig = field(default_factory=BindingsConfig)
    focus: FocusConfig = field(default_factory=FocusConfig)
    deduplication: DeduplicationConfig = field(default_factory=DeduplicationConfig)
    coop_safety: CoopSafetyConfig = field(default_factory=CoopSafetyConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)


def _merge_dataclass(instance: Any, data: dict[str, Any], path: str, errors: list[str]) -> Any:
    if not isinstance(data, dict):
        errors.append(f"{path} must be a mapping/object")
        return instance

    known_fields = instance.__dataclass_fields__
    for key in data:
        if key not in known_fields:
            errors.append(f"Unknown configuration key: {path}.{key}" if path else f"Unknown configuration key: {key}")

    for field_name, field_def in known_fields.items():
        if field_name not in data:
            continue
        raw_val = data[field_name]
        current_val = getattr(instance, field_name)
        child_path = f"{path}.{field_name}" if path else field_name
        if hasattr(current_val, "__dataclass_fields__"):
            _merge_dataclass(current_val, raw_val, child_path, errors)
        else:
            setattr(instance, field_name, raw_val)

    return instance


def _check_range(val: float | int, low: float | int, high: float | int, name: str, errors: list[str]) -> None:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        errors.append(f"{name} must be numeric, got {type(val).__name__}")
        return
    if val < low or val > high:
        errors.append(f"{name}={val} is out of range [{low}, {high}]")


def _check_int_range(val: int, low: int, high: int, name: str, errors: list[str]) -> None:
    if isinstance(val, bool) or not isinstance(val, int):
        errors.append(f"{name} must be an integer, got {type(val).__name__}")
        return
    if val < low or val > high:
        errors.append(f"{name}={val} is out of range [{low}, {high}]")


def _validate_stick(stick: StickProfile, name: str, errors: list[str]) -> None:
    _check_range(stick.inner_deadzone, 0.0, 0.9, f"{name}.inner_deadzone", errors)
    _check_range(stick.outer_deadzone, 0.1, 1.0, f"{name}.outer_deadzone", errors)
    if (
        isinstance(stick.inner_deadzone, (int, float))
        and isinstance(stick.outer_deadzone, (int, float))
        and stick.inner_deadzone >= stick.outer_deadzone
    ):
        errors.append(f"{name}.inner_deadzone ({stick.inner_deadzone}) must be < outer_deadzone ({stick.outer_deadzone})")
    if stick.curve not in {"linear", "power", "s_curve", "cubic"}:
        errors.append(f"{name}.curve invalid: {stick.curve!r}")
    _check_range(stick.exponent, 0.5, 5.0, f"{name}.exponent", errors)
    if stick.smoothing_mode not in {"none", "ema", "one_euro"}:
        errors.append(f"{name}.smoothing_mode invalid: {stick.smoothing_mode!r}")
    _check_range(stick.smoothing_alpha, 0.05, 1.0, f"{name}.smoothing_alpha", errors)
    _check_range(stick.one_euro_min_cutoff, 0.1, 30.0, f"{name}.one_euro_min_cutoff", errors)
    _check_range(stick.one_euro_beta, 0.0, 1.0, f"{name}.one_euro_beta", errors)


def _validate_trigger(trigger: TriggerProfile, name: str, errors: list[str]) -> None:
    _check_range(trigger.press_threshold, 0.05, 0.95, f"{name}.press_threshold", errors)
    _check_range(trigger.release_threshold, 0.01, 0.90, f"{name}.release_threshold", errors)
    if (
        isinstance(trigger.press_threshold, (int, float))
        and isinstance(trigger.release_threshold, (int, float))
        and trigger.release_threshold >= trigger.press_threshold
    ):
        errors.append(
            f"{name}.release_threshold ({trigger.release_threshold}) must be < press_threshold ({trigger.press_threshold})"
        )


def resolve_vk(key_name: str) -> int:
    """Resolve a human-readable key name to a Win32 virtual-key code."""
    upper = key_name.strip().upper()
    if upper not in VK_NAME_MAP:
        raise ValueError(f"Unknown key name: {key_name!r}")
    return VK_NAME_MAP[upper]


def validate_config(cfg: ControllerConfig) -> None:
    """Validate semantic invariants and schema constraints on *cfg*."""
    errors: list[str] = []

    if cfg.schema_version != 1:
        errors.append(f"schema_version must be 1, got {cfg.schema_version!r}")

    if cfg.backend.driver not in {"auto", "xinput", "sdl2", "winmm", "noop"}:
        errors.append(f"backend.driver invalid: {cfg.backend.driver!r}")
    _check_int_range(cfg.backend.controller_index, 0, 3, "backend.controller_index", errors)
    _check_int_range(cfg.backend.poll_reconnect_ms, 100, 5000, "backend.poll_reconnect_ms", errors)

    if not cfg.target.process_names or not all(isinstance(p, str) and p.strip() for p in cfg.target.process_names):
        errors.append("target.process_names must be a non-empty list of process names")
    _check_int_range(cfg.target.attach_delay_ms, 0, 10000, "target.attach_delay_ms", errors)

    _check_int_range(cfg.timing.tick_rate_hz, 30, 250, "timing.tick_rate_hz", errors)
    _check_int_range(cfg.timing.idle_poll_hz, 2, 30, "timing.idle_poll_hz", errors)
    _check_int_range(cfg.timing.max_catchup_ticks, 1, 5, "timing.max_catchup_ticks", errors)

    _validate_stick(cfg.sticks.left, "sticks.left", errors)
    _validate_stick(cfg.sticks.right, "sticks.right", errors)
    _validate_trigger(cfg.triggers.left, "triggers.left", errors)
    _validate_trigger(cfg.triggers.right, "triggers.right", errors)

    if cfg.movement.mode not in {"wasd_8way", "cursor_guided"}:
        errors.append(f"movement.mode invalid: {cfg.movement.mode!r}")
    _check_range(cfg.movement.sector_hysteresis_deg, 0.0, 20.0, "movement.sector_hysteresis_deg", errors)
    _check_range(cfg.movement.engage_threshold, 0.05, 0.9, "movement.engage_threshold", errors)
    _check_range(cfg.movement.sprint_threshold, 0.5, 1.0, "movement.sprint_threshold", errors)
    _check_int_range(cfg.movement.walk_radius_px, 20, 400, "movement.walk_radius_px", errors)
    _check_int_range(cfg.movement.run_radius_px, 60, 700, "movement.run_radius_px", errors)
    if cfg.movement.walk_radius_px >= cfg.movement.run_radius_px:
        errors.append("movement.walk_radius_px must be < movement.run_radius_px")

    if cfg.cursor.combat_mode not in {"orbital_tether", "free_relative"}:
        errors.append(f"cursor.combat_mode invalid: {cfg.cursor.combat_mode!r}")
    if cfg.cursor.dispatch_mode not in {"relative_servo", "absolute_virtual"}:
        errors.append(f"cursor.dispatch_mode invalid: {cfg.cursor.dispatch_mode!r}")
    _check_int_range(cfg.cursor.orbit_radius_x_px, 40, 600, "cursor.orbit_radius_x_px", errors)
    _check_int_range(cfg.cursor.orbit_radius_y_px, 40, 600, "cursor.orbit_radius_y_px", errors)
    _check_int_range(cfg.cursor.center_offset_x_px, -300, 300, "cursor.center_offset_x_px", errors)
    _check_int_range(cfg.cursor.center_offset_y_px, -300, 300, "cursor.center_offset_y_px", errors)
    _check_range(cfg.cursor.servo_gain, 0.1, 1.0, "cursor.servo_gain", errors)
    _check_int_range(cfg.cursor.servo_max_step_px, 4, 120, "cursor.servo_max_step_px", errors)
    _check_range(cfg.cursor.free_speed_px_per_sec, 100.0, 3000.0, "cursor.free_speed_px_per_sec", errors)
    _check_range(cfg.cursor.ui_speed_px_per_sec, 100.0, 2500.0, "cursor.ui_speed_px_per_sec", errors)
    _check_int_range(cfg.cursor.client_margin_px, 2, 100, "cursor.client_margin_px", errors)

    _check_int_range(cfg.combat.overhead_tap_ms, 15, 150, "combat.overhead_tap_ms", errors)
    _check_int_range(cfg.combat.overhead_gap_ms, 15, 150, "combat.overhead_gap_ms", errors)
    _check_int_range(cfg.combat.thrust_alt_lead_ms, 5, 100, "combat.thrust_alt_lead_ms", errors)
    _check_range(cfg.combat.camera_orbit_speed_px_per_sec, 100.0, 2500.0, "combat.camera_orbit_speed_px_per_sec", errors)

    for section_name, section in (("bindings.gameplay", cfg.bindings.gameplay), ("bindings.ui", cfg.bindings.ui)):
        for action_name, expr in asdict(section).items():
            try:
                parse_binding_expr(str(expr))
            except ValueError as exc:
                errors.append(f"{section_name}.{action_name}: {exc}")

    for key_field, key_val in asdict(cfg.bindings.keys).items():
        if isinstance(key_val, list):
            for idx, item in enumerate(key_val):
                try:
                    resolve_vk(item)
                except ValueError as exc:
                    errors.append(f"bindings.keys.{key_field}[{idx}]: {exc}")
        else:
            try:
                resolve_vk(str(key_val))
            except ValueError as exc:
                errors.append(f"bindings.keys.{key_field}: {exc}")

    for field_name, key_list in (
        ("focus.chat_open_keys", cfg.focus.chat_open_keys),
        ("focus.chat_close_keys", cfg.focus.chat_close_keys),
    ):
        for idx, item in enumerate(key_list):
            try:
                resolve_vk(item)
            except ValueError as exc:
                errors.append(f"{field_name}[{idx}]: {exc}")

    if cfg.deduplication.mode not in {
        "auto",
        "suppress_duplicates",
        "yield_to_steam_input",
        "passthrough_native",
        "off",
    }:
        errors.append(f"deduplication.mode invalid: {cfg.deduplication.mode!r}")
    _check_int_range(cfg.deduplication.correlation_window_ms, 10, 200, "deduplication.correlation_window_ms", errors)
    _check_int_range(cfg.deduplication.conflict_threshold, 1, 20, "deduplication.conflict_threshold", errors)
    _check_range(cfg.deduplication.conflict_decay_s, 0.5, 10.0, "deduplication.conflict_decay_s", errors)

    if cfg.logging.level not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
        errors.append(f"logging.level invalid: {cfg.logging.level!r}")
    _check_int_range(cfg.logging.max_bytes, 65536, 52428800, "logging.max_bytes", errors)

    if errors:
        raise ConfigValidationError(errors)


def load_config(path: Path) -> ControllerConfig:
    """Load and validate a TOML or JSON controller configuration file."""
    if is_unsafe_mod_payload_path(path):
        raise ConfigValidationError([f"Refusing to load config from protected mod payload path: {path}"])

    raw_text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        parsed = json.loads(raw_text)
    else:
        parsed = tomllib.loads(raw_text)

    cfg = ControllerConfig()
    errors: list[str] = []
    _merge_dataclass(cfg, parsed, "", errors)
    if errors:
        raise ConfigValidationError(errors)

    validate_config(cfg)
    return cfg


def _format_toml_value(value: Any) -> str:
    """Format a scalar or homogeneous list value as TOML."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, list):
        return "[" + ", ".join(_format_toml_value(item) for item in value) + "]"
    raise TypeError(f"Unsupported TOML value type: {type(value).__name__}")


def _emit_toml_section(data: dict[str, Any], prefix: str, lines: list[str]) -> None:
    scalars: list[tuple[str, Any]] = []
    tables: list[tuple[str, dict[str, Any]]] = []
    for key, val in data.items():
        if isinstance(val, dict):
            tables.append((key, val))
        else:
            scalars.append((key, val))

    if prefix and scalars:
        if lines:
            lines.append("")
        lines.append(f"[{prefix}]")

    for key, val in scalars:
        lines.append(f"{key} = {_format_toml_value(val)}")

    for key, subtable in tables:
        sub_prefix = f"{prefix}.{key}" if prefix else key
        _emit_toml_section(subtable, sub_prefix, lines)


def _serialize_toml(data: dict[str, Any]) -> str:
    """Serialize a nested configuration dictionary into valid TOML."""
    lines: list[str] = []
    _emit_toml_section(data, "", lines)
    return "\n".join(lines) + "\n"


def default_config_toml_text() -> str:
    """Return the canonical commented default TOML configuration."""
    try:
        packaged = resources.files("rotulus").joinpath("default_config.toml")
        if packaged.is_file():
            return packaged.read_text(encoding="utf-8")
    except (FileNotFoundError, ModuleNotFoundError, OSError):
        pass

    repo_default = Path(__file__).resolve().parent.parent / "config" / "default_config.toml"
    if repo_default.is_file():
        return repo_default.read_text(encoding="utf-8")

    return _serialize_toml(asdict(ControllerConfig()))


def ensure_default_config(path: Path, force: bool = False) -> Path:
    """Create the default configuration file atomically at *path* if missing."""
    if is_unsafe_mod_payload_path(path):
        raise ConfigValidationError([f"Refusing to write config inside protected mod payload path: {path}"])

    if path.exists() and not force:
        return path

    path.parent.mkdir(parents=True, exist_ok=True)
    content = default_config_toml_text()
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(content, encoding="utf-8")
    os.replace(tmp_path, path)
    return path


def save_config(cfg: ControllerConfig, path: Path) -> Path:
    """Validate and atomically write *cfg* as TOML to *path*."""
    if is_unsafe_mod_payload_path(path):
        raise ConfigValidationError([f"Refusing to write config inside protected mod payload path: {path}"])

    validate_config(cfg)
    header = (
        "# Rotulus Controller Configuration (Exanima + Veliathon/UnofficialExanimaMPMod)\n"
        "# Persisted outside gui/game-files/ so mod updates never overwrite your settings.\n\n"
    )
    content = header + _serialize_toml(asdict(cfg))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(content, encoding="utf-8")
    os.replace(tmp_path, path)
    return path
