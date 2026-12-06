"""INI configuration reader/writer matching native rotulus_controller.dll (rotulus.ini)."""

from __future__ import annotations

import configparser
import os
from dataclasses import dataclass, field
from pathlib import Path

ACTION_SPECS: tuple[tuple[str, str, str, int], ...] = (
    ("MoveForward", "Move Forward (L-Stick Up)", "W", 0),
    ("MoveLeft", "Move Left (L-Stick Left)", "A", 0),
    ("MoveBack", "Move Back (L-Stick Down)", "S", 0),
    ("MoveRight", "Move Right (L-Stick Right)", "D", 0),
    ("RightTrigger", "Right Trigger (RT / R2)", "MOUSE_LEFT", 0),
    ("LeftTrigger", "Left Trigger (LT / L2)", "MOUSE_RIGHT", 0),
    ("RightShoulder", "Right Bumper (RB / R1)", "SHIFT", 0),
    ("LeftShoulder", "Left Bumper (LB / L1)", "ALT", 0),
    ("West", "West (X / Square / Y-Switch)", "TAB", 1),
    ("South", "South (A / Cross / B-Switch)", "E", 0),
    ("North", "North (Y / Triangle / X-Switch)", "I", 1),
    ("East", "East (B / Circle / A-Switch)", "SPACE", 0),
    ("DpadUp", "D-Pad Up", "Q", 1),
    ("DpadDown", "D-Pad Down", "R", 1),
    ("DpadLeft", "D-Pad Left", "LEFT", 0),
    ("DpadRight", "D-Pad Right", "RIGHT", 0),
    ("LeftStick", "Left Stick Click (L3)", "C", 1),
    ("RightStick", "Right Stick Click (R3)", "V", 1),
    ("Back", "Back / Select / Share", "J", 1),
    ("Start", "Start / Menu / Options", "ESC", 1),
)

_NAMED_CODES: dict[str, int] = {
    "NONE": 0,
    "DISABLED": 0,
    "TAB": 9,
    "ENTER": 13,
    "RETURN": 13,
    "ESC": 27,
    "ESCAPE": 27,
    "SPACE": 32,
    "LEFT": 37,
    "UP": 38,
    "RIGHT": 39,
    "DOWN": 40,
    "SHIFT": 160,
    "LSHIFT": 160,
    "RSHIFT": 161,
    "CTRL": 162,
    "CONTROL": 162,
    "LCTRL": 162,
    "LCONTROL": 162,
    "RCTRL": 163,
    "RCONTROL": 163,
    "ALT": 164,
    "LMENU": 164,
    "LALT": 164,
    "RMENU": 165,
    "RALT": 165,
    "MOUSE_LEFT": 256,
    "LMB": 256,
    "MOUSE_RIGHT": 257,
    "RMB": 257,
    "MOUSE_MIDDLE": 258,
    "MMB": 258,
    "MOUSE_X1": 259,
    "MOUSE_X2": 260,
}

_CODE_TO_NAME: dict[int, str] = {
    0: "NONE",
    9: "TAB",
    13: "ENTER",
    27: "ESC",
    32: "SPACE",
    37: "LEFT",
    38: "UP",
    39: "RIGHT",
    40: "DOWN",
    16: "SHIFT",
    160: "SHIFT",
    161: "RSHIFT",
    17: "CTRL",
    162: "CTRL",
    163: "RCTRL",
    18: "ALT",
    164: "ALT",
    165: "RALT",
    256: "MOUSE_LEFT",
    257: "MOUSE_RIGHT",
    258: "MOUSE_MIDDLE",
    259: "MOUSE_X1",
    260: "MOUSE_X2",
}

KEY_CHOICES: tuple[str, ...] = (
    "NONE",
    "MOUSE_LEFT",
    "MOUSE_RIGHT",
    "MOUSE_MIDDLE",
    "W",
    "A",
    "S",
    "D",
    "E",
    "Q",
    "R",
    "I",
    "J",
    "C",
    "V",
    "F",
    "G",
    "B",
    "M",
    "TAB",
    "SHIFT",
    "CTRL",
    "ALT",
    "SPACE",
    "ESC",
    "ENTER",
    "LEFT",
    "RIGHT",
    "UP",
    "DOWN",
    "1",
    "2",
    "3",
    "4",
)


def normalize_output_label(text: str, fallback: str = "NONE") -> str:
    raw = text.strip().upper()
    if not raw:
        return fallback
    if raw in _NAMED_CODES:
        return _CODE_TO_NAME[_NAMED_CODES[raw]]
    if len(raw) == 1 and (("A" <= raw <= "Z") or ("0" <= raw <= "9")):
        return raw
    if raw.startswith("F") and raw[1:].isdigit():
        fn = int(raw[1:])
        if 1 <= fn <= 24:
            return f"F{fn}"
    if raw.startswith("VK:") and raw[3:].isdigit():
        n = int(raw[3:])
        if 1 <= n <= 254:
            return _CODE_TO_NAME.get(n, chr(n) if (65 <= n <= 90 or 48 <= n <= 57) else f"VK:{n}")
    if raw.isdigit():
        n = int(raw)
        if n in _CODE_TO_NAME:
            return _CODE_TO_NAME[n]
        if (65 <= n <= 90) or (48 <= n <= 57):
            return chr(n)
        if 112 <= n <= 135:
            return f"F{n - 111}"
        if 1 <= n <= 254:
            return f"VK:{n}"
    raise ValueError(f"Unsupported key/mouse binding: {text!r}")


def resolve_ini_path(explicit: str | Path | None = None, env: dict[str, str] | None = None) -> Path:
    env_map = os.environ if env is None else env
    if explicit is not None and str(explicit).strip():
        return Path(explicit).expanduser()
    override = env_map.get("ROTULUS_CONFIG_PATH", "").strip()
    if override:
        return Path(override).expanduser()
    appdata = env_map.get("APPDATA", "").strip()
    if appdata:
        return Path(appdata) / "Rotulus" / "rotulus.ini"
    return Path.home() / ".config" / "rotulus" / "rotulus.ini"


def resolve_log_path(config_path: Path | None = None) -> Path:
    cfg = config_path if config_path is not None else resolve_ini_path()
    return cfg.parent / "rotulus.log"


@dataclass(slots=True)
class IniConfig:
    enabled: bool = True
    backend: int = 0  # 0=Auto (XInput/Steam -> SDL2 -> WinMM), 1=XInput, 2=SDL2, 3=WinMM
    controller_index: int = 0
    poll_hz: int = 240
    auto_connect_rest_ms: int = 200
    toggle_key: str = "F8"
    toggle_chord_back_start: bool = True
    toggle_beep: bool = True
    toggle_rumble: bool = True
    log_level: int = 1

    left_deadzone_pct: float = 16.0
    move_threshold_pct: float = 20.0
    sector_hysteresis_deg: float = 6.0
    trigger_threshold_pct: float = 25.0
    trigger_release_pct: float = 12.0

    right_deadzone_pct: float = 12.0
    cursor_speed: float = 950.0
    cursor_curve: float = 1.6
    cursor_smoothing_ms: float = 12.0
    invert_y: bool = False
    clamp_to_client: bool = True
    client_margin_px: int = 8

    bindings: dict[str, str] = field(default_factory=lambda: {name: key for name, _, key, _ in ACTION_SPECS})
    modes: dict[str, int] = field(default_factory=lambda: {name: mode for name, _, _, mode in ACTION_SPECS})


def _clamp_ini(cfg: IniConfig) -> None:
    cfg.backend = max(0, min(3, int(cfg.backend)))
    cfg.controller_index = max(0, min(3, int(cfg.controller_index)))
    cfg.poll_hz = max(60, min(500, int(cfg.poll_hz)))
    cfg.auto_connect_rest_ms = max(0, min(2000, int(cfg.auto_connect_rest_ms)))
    cfg.log_level = max(0, min(2, int(cfg.log_level)))
    cfg.left_deadzone_pct = max(0.0, min(80.0, float(cfg.left_deadzone_pct)))
    cfg.move_threshold_pct = max(5.0, min(90.0, float(cfg.move_threshold_pct)))
    cfg.sector_hysteresis_deg = max(0.0, min(20.0, float(cfg.sector_hysteresis_deg)))
    cfg.trigger_threshold_pct = max(5.0, min(95.0, float(cfg.trigger_threshold_pct)))
    cfg.trigger_release_pct = max(1.0, min(cfg.trigger_threshold_pct - 1.0, float(cfg.trigger_release_pct)))
    cfg.right_deadzone_pct = max(0.0, min(80.0, float(cfg.right_deadzone_pct)))
    cfg.cursor_speed = max(100.0, min(3000.0, float(cfg.cursor_speed)))
    cfg.cursor_curve = max(0.5, min(4.0, float(cfg.cursor_curve)))
    cfg.cursor_smoothing_ms = max(0.0, min(100.0, float(cfg.cursor_smoothing_ms)))
    cfg.client_margin_px = max(0, min(100, int(cfg.client_margin_px)))


def load_ini_config(path: Path) -> IniConfig:
    cfg = IniConfig()
    if not path.is_file():
        return cfg

    cp = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=(";", "#"))
    cp.optionxform = str
    cp.read_string(path.read_text(encoding="utf-8-sig"))

    def _b(sec: str, key: str, default: bool) -> bool:
        val = cp.get(sec, key, fallback="").strip().lower()
        if val in ("1", "true", "yes", "on"):
            return True
        if val in ("0", "false", "no", "off"):
            return False
        return default

    def _i(sec: str, key: str, default: int) -> int:
        try:
            return int(cp.get(sec, key, fallback=str(default)).strip())
        except ValueError:
            return default

    def _f(sec: str, key: str, default: float) -> float:
        try:
            return float(cp.get(sec, key, fallback=str(default)).strip())
        except ValueError:
            return default

    cfg.enabled = _b("General", "Enabled", cfg.enabled)
    cfg.backend = _i("General", "Backend", cfg.backend)
    cfg.controller_index = _i("General", "ControllerIndex", cfg.controller_index)
    cfg.poll_hz = _i("General", "PollHz", cfg.poll_hz)
    cfg.auto_connect_rest_ms = _i("General", "AutoConnectRestMs", cfg.auto_connect_rest_ms)
    raw_tog = cp.get("General", "ToggleKey", fallback=cfg.toggle_key).strip()
    try:
        cfg.toggle_key = normalize_output_label(raw_tog, cfg.toggle_key)
    except ValueError:
        pass
    cfg.toggle_chord_back_start = _b("General", "ToggleChordBackStart", cfg.toggle_chord_back_start)
    cfg.toggle_beep = _b("General", "ToggleBeep", cfg.toggle_beep)
    cfg.toggle_rumble = _b("General", "ToggleRumble", cfg.toggle_rumble)
    cfg.log_level = _i("General", "LogLevel", cfg.log_level)

    cfg.left_deadzone_pct = _f("Movement", "LeftDeadzonePercent", cfg.left_deadzone_pct)
    cfg.move_threshold_pct = _f("Movement", "MoveThresholdPercent", cfg.move_threshold_pct)
    cfg.sector_hysteresis_deg = _f("Movement", "SectorHysteresisDeg", cfg.sector_hysteresis_deg)
    cfg.trigger_threshold_pct = _f("Movement", "TriggerThresholdPercent", cfg.trigger_threshold_pct)
    cfg.trigger_release_pct = _f("Movement", "TriggerReleasePercent", cfg.trigger_release_pct)

    cfg.right_deadzone_pct = _f("Cursor", "RightDeadzonePercent", cfg.right_deadzone_pct)
    cfg.cursor_speed = _f("Cursor", "CursorSpeed", cfg.cursor_speed)
    cfg.cursor_curve = _f("Cursor", "CursorCurve", cfg.cursor_curve)
    cfg.cursor_smoothing_ms = _f("Cursor", "CursorSmoothingMs", cfg.cursor_smoothing_ms)
    cfg.invert_y = _b("Cursor", "InvertY", cfg.invert_y)
    cfg.clamp_to_client = _b("Cursor", "ClampToClient", cfg.clamp_to_client)
    cfg.client_margin_px = _i("Cursor", "ClientMarginPx", cfg.client_margin_px)

    for act_name, _lbl, def_key, def_mode in ACTION_SPECS:
        raw_bind = cp.get("Bindings", act_name, fallback=def_key)
        try:
            cfg.bindings[act_name] = normalize_output_label(raw_bind, def_key)
        except ValueError:
            cfg.bindings[act_name] = def_key
        m = _i("Modes", act_name, def_mode)
        cfg.modes[act_name] = m if m in (0, 1, 2) else def_mode

    _clamp_ini(cfg)
    return cfg


def save_ini_config(cfg: IniConfig, path: Path) -> Path:
    _clamp_ini(cfg)
    cfg.toggle_key = normalize_output_label(cfg.toggle_key, "F8")
    for act_name, _lbl, def_key, def_mode in ACTION_SPECS:
        cfg.bindings[act_name] = normalize_output_label(cfg.bindings.get(act_name, def_key), def_key)
        m = int(cfg.modes.get(act_name, def_mode))
        cfg.modes[act_name] = m if m in (0, 1, 2) else def_mode

    lines = [
        "; Rotulus Controller Configuration (Exanima Singleplayer & UEMM Co-op)",
        "; Press F8 or Back+Start in-game anytime to pause/resume controller input.",
        "",
        "[General]",
        f"Enabled={1 if cfg.enabled else 0}",
        f"Backend={cfg.backend}",
        f"ControllerIndex={cfg.controller_index}",
        f"PollHz={cfg.poll_hz}",
        f"AutoConnectRestMs={cfg.auto_connect_rest_ms}",
        f"ToggleKey={cfg.toggle_key}",
        f"ToggleChordBackStart={1 if cfg.toggle_chord_back_start else 0}",
        f"ToggleBeep={1 if cfg.toggle_beep else 0}",
        f"ToggleRumble={1 if cfg.toggle_rumble else 0}",
        f"LogLevel={cfg.log_level}",
        "",
        "[Movement]",
        f"LeftDeadzonePercent={cfg.left_deadzone_pct:g}",
        f"MoveThresholdPercent={cfg.move_threshold_pct:g}",
        f"SectorHysteresisDeg={cfg.sector_hysteresis_deg:g}",
        f"TriggerThresholdPercent={cfg.trigger_threshold_pct:g}",
        f"TriggerReleasePercent={cfg.trigger_release_pct:g}",
        "",
        "[Cursor]",
        f"RightDeadzonePercent={cfg.right_deadzone_pct:g}",
        f"CursorSpeed={cfg.cursor_speed:g}",
        f"CursorCurve={cfg.cursor_curve:g}",
        f"CursorSmoothingMs={cfg.cursor_smoothing_ms:g}",
        f"InvertY={1 if cfg.invert_y else 0}",
        f"ClampToClient={1 if cfg.clamp_to_client else 0}",
        f"ClientMarginPx={cfg.client_margin_px}",
        "",
        "[Bindings]",
    ]
    for act_name, _lbl, def_key, _def_mode in ACTION_SPECS:
        lines.append(f"{act_name}={cfg.bindings.get(act_name, def_key)}")

    lines.extend(["", "[Modes]", "; 0=Hold, 1=Pulse, 2=Toggle"])
    for act_name, _lbl, _def_key, def_mode in ACTION_SPECS:
        lines.append(f"{act_name}={cfg.modes.get(act_name, def_mode)}")

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".ini.tmp")
    tmp_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(tmp_path, path)
    return path


def ensure_default_ini_config(path: Path) -> Path:
    if path.is_file():
        return path
    return save_ini_config(IniConfig(), path)
