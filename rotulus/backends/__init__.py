"""Controller backend factory with documented fallback chain."""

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
from rotulus.backends.xinput import XInputBackend
from rotulus.config import BackendConfig


def create_backend(cfg: BackendConfig) -> ControllerBackend:
    """Create a controller backend according to ``cfg.driver`` with clean fallback."""
    driver = cfg.driver.lower()
    if driver == "noop":
        return NoopBackend()
    if driver == "xinput":
        return XInputBackend(poll_reconnect_ms=cfg.poll_reconnect_ms)
    if driver == "sdl2":
        return SDL2Backend(sdl2_dll_path=cfg.sdl2_dll_path, poll_reconnect_ms=cfg.poll_reconnect_ms)
    if driver == "auto":
        try:
            return XInputBackend(poll_reconnect_ms=cfg.poll_reconnect_ms)
        except BackendUnavailableError:
            pass
        try:
            return SDL2Backend(sdl2_dll_path=cfg.sdl2_dll_path, poll_reconnect_ms=cfg.poll_reconnect_ms)
        except BackendUnavailableError:
            pass
        return NoopBackend()

    raise ValueError(f"Unsupported backend driver: {cfg.driver!r}")


__all__ = [
    "BackendUnavailableError",
    "ControllerBackend",
    "InputDispatcher",
    "MockBackend",
    "NoopBackend",
    "RecordingDispatcher",
    "SDL2Backend",
    "XInputBackend",
    "create_backend",
]
