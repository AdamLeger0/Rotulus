"""Optional SDL2 GameController backend via ctypes (DualSense/DualShock/Switch)."""

from __future__ import annotations

import ctypes
from pathlib import Path

from rotulus.backends.base import BackendUnavailableError
from rotulus.types import Button, GamepadState

SDL_INIT_GAMECONTROLLER = 0x00002000

# SDL_GameControllerButton enum mapping -> Rotulus Button bitflags
_SDL_BUTTON_MAP: tuple[tuple[int, Button], ...] = (
    (0, Button.A),
    (1, Button.B),
    (2, Button.X),
    (3, Button.Y),
    (4, Button.BACK),
    (6, Button.START),
    (7, Button.LEFT_THUMB),
    (8, Button.RIGHT_THUMB),
    (9, Button.LB),
    (10, Button.RB),
    (11, Button.DPAD_UP),
    (12, Button.DPAD_DOWN),
    (13, Button.DPAD_LEFT),
    (14, Button.DPAD_RIGHT),
)


class SDL2Backend:
    """Optional SDL2 GameController backend when SDL2.dll is supplied."""

    name = "sdl2"

    def __init__(self, sdl2_dll_path: str = "", poll_reconnect_ms: int = 750) -> None:
        candidates = [sdl2_dll_path] if sdl2_dll_path.strip() else []
        candidates.extend(["SDL2.dll", "libSDL2.so", "SDL2"])

        self._dll = None
        for candidate in candidates:
            if not candidate:
                continue
            try:
                if Path(candidate).suffix and Path(candidate).is_absolute() and not Path(candidate).exists():
                    continue
                self._dll = ctypes.CDLL(candidate)
                break
            except OSError:
                continue

        if self._dll is None:
            raise BackendUnavailableError("SDL2 shared library could not be loaded")

        self._configure_signatures()
        if self._dll.SDL_InitSubSystem(SDL_INIT_GAMECONTROLLER) != 0:
            raise BackendUnavailableError("SDL_InitSubSystem(SDL_INIT_GAMECONTROLLER) failed")

        self._handles: dict[int, ctypes.c_void_p] = {}
        self._reconnect_ns = max(100, poll_reconnect_ms) * 1_000_000
        self._next_probe_ns: dict[int, int] = {}
        self._packet_counter = 0

    def _configure_signatures(self) -> None:
        self._dll.SDL_InitSubSystem.argtypes = [ctypes.c_uint32]
        self._dll.SDL_InitSubSystem.restype = ctypes.c_int
        self._dll.SDL_QuitSubSystem.argtypes = [ctypes.c_uint32]
        self._dll.SDL_QuitSubSystem.restype = None
        self._dll.SDL_GameControllerUpdate.argtypes = []
        self._dll.SDL_GameControllerUpdate.restype = None
        self._dll.SDL_IsGameController.argtypes = [ctypes.c_int]
        self._dll.SDL_IsGameController.restype = ctypes.c_int
        self._dll.SDL_GameControllerOpen.argtypes = [ctypes.c_int]
        self._dll.SDL_GameControllerOpen.restype = ctypes.c_void_p
        self._dll.SDL_GameControllerClose.argtypes = [ctypes.c_void_p]
        self._dll.SDL_GameControllerClose.restype = None
        self._dll.SDL_GameControllerGetAttached.argtypes = [ctypes.c_void_p]
        self._dll.SDL_GameControllerGetAttached.restype = ctypes.c_int
        self._dll.SDL_GameControllerGetAxis.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self._dll.SDL_GameControllerGetAxis.restype = ctypes.c_int16
        self._dll.SDL_GameControllerGetButton.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self._dll.SDL_GameControllerGetButton.restype = ctypes.c_uint8

    def _ensure_handle(self, index: int, now_ns: int) -> ctypes.c_void_p | None:
        handle = self._handles.get(index)
        if handle and self._dll.SDL_GameControllerGetAttached(handle):
            return handle

        if handle:
            self._dll.SDL_GameControllerClose(handle)
            self._handles.pop(index, None)

        if now_ns and now_ns < self._next_probe_ns.get(index, 0):
            return None

        if self._dll.SDL_IsGameController(index):
            opened = self._dll.SDL_GameControllerOpen(index)
            if opened:
                self._handles[index] = opened
                self._next_probe_ns.pop(index, None)
                return opened

        if now_ns:
            self._next_probe_ns[index] = now_ns + self._reconnect_ns
        return None

    def poll(self, controller_index: int, now_ns: int = 0) -> GamepadState:
        self._dll.SDL_GameControllerUpdate()
        handle = self._ensure_handle(controller_index, now_ns)
        if not handle:
            return GamepadState(connected=False, backend_name=self.name)

        self._packet_counter += 1
        buttons = Button.NONE
        for sdl_btn, rot_btn in _SDL_BUTTON_MAP:
            if self._dll.SDL_GameControllerGetButton(handle, sdl_btn):
                buttons |= rot_btn

        lx = max(-1.0, self._dll.SDL_GameControllerGetAxis(handle, 0) / 32767.0)
        # SDL2 GameController Y-axis is negative-up; invert to match XInput positive-up.
        ly = -max(-1.0, self._dll.SDL_GameControllerGetAxis(handle, 1) / 32767.0)
        rx = max(-1.0, self._dll.SDL_GameControllerGetAxis(handle, 2) / 32767.0)
        ry = -max(-1.0, self._dll.SDL_GameControllerGetAxis(handle, 3) / 32767.0)
        lt = max(0.0, self._dll.SDL_GameControllerGetAxis(handle, 4) / 32767.0)
        rt = max(0.0, self._dll.SDL_GameControllerGetAxis(handle, 5) / 32767.0)

        return GamepadState(
            connected=True,
            packet_number=self._packet_counter,
            buttons=buttons,
            left_trigger=lt,
            right_trigger=rt,
            left_x=lx,
            left_y=ly,
            right_x=rx,
            right_y=ry,
            backend_name=self.name,
        )

    def close(self) -> None:
        for handle in self._handles.values():
            if handle:
                self._dll.SDL_GameControllerClose(handle)
        self._handles.clear()
        self._dll.SDL_QuitSubSystem(SDL_INIT_GAMECONTROLLER)
