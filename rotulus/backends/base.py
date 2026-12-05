"""Backend and input-dispatcher protocols plus deterministic test doubles."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from rotulus.types import GamepadState


class BackendUnavailableError(RuntimeError):
    """Raised when a requested controller backend cannot be initialized."""


class ControllerBackend(Protocol):
    name: str

    def poll(self, controller_index: int, now_ns: int = 0) -> GamepadState:
        ...

    def close(self) -> None:
        ...


class InputDispatcher(Protocol):
    @property
    def uipi_blocked(self) -> bool:
        ...

    def set_key(self, vk: int, pressed: bool) -> None:
        ...

    def set_mouse_button(self, button: str, pressed: bool) -> None:
        ...

    def move_mouse_relative(self, dx: int, dy: int) -> None:
        ...

    def move_mouse_absolute(self, x: int, y: int) -> None:
        ...

    def scroll_wheel(self, delta: int) -> None:
        ...

    def release_all(self) -> None:
        ...

    def active_keys(self) -> set[int]:
        ...

    def active_mouse_buttons(self) -> set[str]:
        ...


class NoopBackend:
    """Fallback backend when no physical controller API is available."""

    name = "noop"

    def poll(self, controller_index: int, now_ns: int = 0) -> GamepadState:
        return GamepadState(connected=False, backend_name=self.name)

    def close(self) -> None:
        return None


class MockBackend:
    """Deterministic backend for unit and co-op integration tests."""

    name = "mock"

    def __init__(self, initial: GamepadState | None = None) -> None:
        self.state = initial or GamepadState(connected=True, backend_name=self.name)

    def poll(self, controller_index: int, now_ns: int = 0) -> GamepadState:
        return self.state

    def close(self) -> None:
        return None


@dataclass(slots=True)
class RecordedEvent:
    kind: str
    detail: tuple[object, ...]


@dataclass(slots=True)
class RecordingDispatcher:
    """In-memory dispatcher that tracks held state and records every emitted event."""

    events: list[RecordedEvent] = field(default_factory=list)
    _pressed_keys: set[int] = field(default_factory=set)
    _pressed_mouse: set[str] = field(default_factory=set)
    cursor_x: int = 640
    cursor_y: int = 360
    _uipi_blocked: bool = False

    @property
    def uipi_blocked(self) -> bool:
        return self._uipi_blocked

    def set_key(self, vk: int, pressed: bool) -> None:
        if pressed:
            if vk not in self._pressed_keys:
                self._pressed_keys.add(vk)
                self.events.append(RecordedEvent("key_down", (vk,)))
        else:
            if vk in self._pressed_keys:
                self._pressed_keys.remove(vk)
                self.events.append(RecordedEvent("key_up", (vk,)))

    def set_mouse_button(self, button: str, pressed: bool) -> None:
        if pressed:
            if button not in self._pressed_mouse:
                self._pressed_mouse.add(button)
                self.events.append(RecordedEvent("mouse_down", (button,)))
        else:
            if button in self._pressed_mouse:
                self._pressed_mouse.remove(button)
                self.events.append(RecordedEvent("mouse_up", (button,)))

    def move_mouse_relative(self, dx: int, dy: int) -> None:
        if dx == 0 and dy == 0:
            return
        self.cursor_x += dx
        self.cursor_y += dy
        self.events.append(RecordedEvent("mouse_move_rel", (dx, dy)))

    def move_mouse_absolute(self, x: int, y: int) -> None:
        self.cursor_x = x
        self.cursor_y = y
        self.events.append(RecordedEvent("mouse_move_abs", (x, y)))

    def scroll_wheel(self, delta: int) -> None:
        if delta != 0:
            self.events.append(RecordedEvent("mouse_wheel", (delta,)))

    def release_all(self) -> None:
        for vk in sorted(self._pressed_keys):
            self.events.append(RecordedEvent("key_up", (vk,)))
        self._pressed_keys.clear()
        for btn in sorted(self._pressed_mouse):
            self.events.append(RecordedEvent("mouse_up", (btn,)))
        self._pressed_mouse.clear()

    def active_keys(self) -> set[int]:
        return set(self._pressed_keys)

    def active_mouse_buttons(self) -> set[str]:
        return set(self._pressed_mouse)
