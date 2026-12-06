"""Controller backend factory with runtime auto-fallback across XInput, SDL2, and WinMM."""

from __future__ import annotations

from rotulus.backends.base import (
    BackendUnavailableError,
    ControllerBackend,
    InputDispatcher,
    MockBackend,
    NoopBackend,
    RecordingDispatcher,
)
from rotulus.backends.sdl2 import SDL2Backend
from rotulus.backends.winmm_gamepad import WinMMGamepadBackend
from rotulus.backends.xinput import XInputBackend
from rotulus.config import BackendConfig
from rotulus.types import GamepadState


class AutoBackend:
    """Composite backend that dynamically probes XInput -> SDL2 -> WinMM for a connected pad."""

    def __init__(self, backends: list[ControllerBackend]) -> None:
        self._backends = backends
        self._active_index: int | None = None
        self.name = backends[0].name if backends else "auto:none"

    def poll(self, controller_index: int, now_ns: int = 0) -> GamepadState:
        if self._active_index is not None:
            active = self._backends[self._active_index]
            state = active.poll(controller_index, now_ns=now_ns)
            if state.connected:
                self.name = state.backend_name or active.name
                return state
            self._active_index = None

        for idx, backend in enumerate(self._backends):
            state = backend.poll(controller_index, now_ns=now_ns)
            if state.connected:
                self._active_index = idx
                self.name = state.backend_name or backend.name
                return state

        self.name = "auto:none"
        return GamepadState(connected=False, backend_name=self.name)

    def close(self) -> None:
        for backend in self._backends:
            try:
                backend.close()
            except Exception:
                pass
        self._active_index = None


def create_backend(cfg: BackendConfig) -> ControllerBackend:
    """Create a controller backend according to ``cfg.driver`` with clean fallback."""
    driver = cfg.driver.lower()
    if driver == "noop":
        return NoopBackend()
    if driver == "xinput":
        return XInputBackend(poll_reconnect_ms=cfg.poll_reconnect_ms)
    if driver == "sdl2":
        return SDL2Backend(sdl2_dll_path=cfg.sdl2_dll_path, poll_reconnect_ms=cfg.poll_reconnect_ms)
    if driver == "winmm":
        return WinMMGamepadBackend(poll_reconnect_ms=cfg.poll_reconnect_ms)
    if driver == "auto":
        candidates: list[ControllerBackend] = []
        try:
            candidates.append(XInputBackend(poll_reconnect_ms=cfg.poll_reconnect_ms, scan_all_slots=True))
        except BackendUnavailableError:
            pass
        try:
            candidates.append(SDL2Backend(sdl2_dll_path=cfg.sdl2_dll_path, poll_reconnect_ms=cfg.poll_reconnect_ms))
        except BackendUnavailableError:
            pass
        try:
            candidates.append(WinMMGamepadBackend(poll_reconnect_ms=cfg.poll_reconnect_ms))
        except BackendUnavailableError:
            pass
        if candidates:
            return AutoBackend(candidates)
        return NoopBackend()

    raise ValueError(f"Unsupported backend driver: {cfg.driver!r}")


__all__ = [
    "AutoBackend",
    "BackendUnavailableError",
    "ControllerBackend",
    "InputDispatcher",
    "MockBackend",
    "NoopBackend",
    "RecordingDispatcher",
    "SDL2Backend",
    "WinMMGamepadBackend",
    "XInputBackend",
    "create_backend",
]
