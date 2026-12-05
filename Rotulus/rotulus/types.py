"""Core data types and constants for Rotulus controller input handling."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, IntFlag

# Embedded into every Win32 SendInput event (dwExtraInfo) so Rotulus and
# deduplication probes can distinguish synthetic controller output from real
# player keyboard/mouse or third-party remapper input.
ROTULUS_EXTRA_INFO: int = 0x524F5455  # "ROTU"


class Button(IntFlag):
    """Gamepad digital buttons aligned to standard XInput bitmask layout."""

    NONE = 0x0000
    DPAD_UP = 0x0001
    DPAD_DOWN = 0x0002
    DPAD_LEFT = 0x0004
    DPAD_RIGHT = 0x0008
    START = 0x0010
    BACK = 0x0020
    LEFT_THUMB = 0x0040
    RIGHT_THUMB = 0x0080
    LB = 0x0100
    RB = 0x0200
    A = 0x1000
    B = 0x2000
    X = 0x4000
    Y = 0x8000


BUTTON_NAME_MAP: dict[str, Button] = {
    "DPAD_UP": Button.DPAD_UP,
    "DPAD_DOWN": Button.DPAD_DOWN,
    "DPAD_LEFT": Button.DPAD_LEFT,
    "DPAD_RIGHT": Button.DPAD_RIGHT,
    "START": Button.START,
    "BACK": Button.BACK,
    "LEFT_THUMB": Button.LEFT_THUMB,
    "RIGHT_THUMB": Button.RIGHT_THUMB,
    "LB": Button.LB,
    "RB": Button.RB,
    "A": Button.A,
    "B": Button.B,
    "X": Button.X,
    "Y": Button.Y,
}

TRIGGER_NAMES: frozenset[str] = frozenset({"LT", "RT"})


class ControlMode(Enum):
    """High-level input routing and suspension state."""

    GAMEPLAY_EXPLORATION = "gameplay_exploration"
    GAMEPLAY_COMBAT = "gameplay_combat"
    UI_CURSOR = "ui_cursor"
    SUSPENDED_FOCUS = "suspended_focus"
    SUSPENDED_CHAT = "suspended_chat"
    SUSPENDED_MANUAL = "suspended_manual"
    YIELDED_DEDUP = "yielded_dedup"

    @property
    def is_suspended(self) -> bool:
        return self in {
            ControlMode.SUSPENDED_FOCUS,
            ControlMode.SUSPENDED_CHAT,
            ControlMode.SUSPENDED_MANUAL,
            ControlMode.YIELDED_DEDUP,
        }


@dataclass(slots=True)
class GamepadState:
    """Normalized snapshot of a controller's state for a single tick."""

    connected: bool = False
    packet_number: int = 0
    buttons: Button = Button.NONE
    left_trigger: float = 0.0
    right_trigger: float = 0.0
    left_x: float = 0.0
    left_y: float = 0.0
    right_x: float = 0.0
    right_y: float = 0.0
    backend_name: str = "noop"


@dataclass(frozen=True, slots=True)
class WindowInfo:
    """Snapshot of the active foreground OS window and cursor state."""

    hwnd: int
    pid: int
    process_name: str
    title: str
    is_iconic: bool
    client_rect: tuple[int, int, int, int]
    cursor_pos: tuple[int, int]
    cursor_visible: bool = True
    cursor_clipped: bool = False

    @property
    def client_width(self) -> int:
        return max(0, self.client_rect[2] - self.client_rect[0])

    @property
    def client_height(self) -> int:
        return max(0, self.client_rect[3] - self.client_rect[1])

    @property
    def client_center(self) -> tuple[int, int]:
        left, top, right, bottom = self.client_rect
        return ((left + right) // 2, (top + bottom) // 2)


@dataclass(frozen=True, slots=True)
class BindingChord:
    """Parsed representation of a controller input binding (button, trigger, or chord)."""

    raw: str
    buttons: Button = Button.NONE
    triggers: frozenset[str] = field(default_factory=frozenset)


def parse_binding_expr(expr: str) -> BindingChord:
    """Parse a binding string like ``'RT'``, ``'Y'``, or ``'BACK+START'``."""
    tokens = [tok.strip().upper() for tok in expr.split("+") if tok.strip()]
    if not tokens:
        raise ValueError("Binding expression cannot be empty")

    buttons = Button.NONE
    triggers: set[str] = set()
    for token in tokens:
        if token in BUTTON_NAME_MAP:
            buttons |= BUTTON_NAME_MAP[token]
        elif token in TRIGGER_NAMES:
            triggers.add(token)
        else:
            raise ValueError(f"Unknown controller binding token: {token!r}")

    return BindingChord(raw="+".join(tokens), buttons=buttons, triggers=frozenset(triggers))
