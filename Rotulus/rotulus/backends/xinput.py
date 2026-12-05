"""Win32 XInput ctypes backend with DLL fallback and throttled disconnect polling."""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

from rotulus.backends.base import BackendUnavailableError
from rotulus.types import Button, GamepadState

ERROR_SUCCESS = 0
ERROR_DEVICE_NOT_CONNECTED = 1167


class XINPUT_GAMEPAD(ctypes.Structure):
    _fields_ = [
        ("wButtons", wintypes.WORD),
        ("bLeftTrigger", wintypes.BYTE),
        ("bRightTrigger", wintypes.BYTE),
        ("sThumbLX", ctypes.c_short),
        ("sThumbLY", ctypes.c_short),
        ("sThumbRX", ctypes.c_short),
        ("sThumbRY", ctypes.c_short),
    ]


class XINPUT_STATE(ctypes.Structure):
    _fields_ = [
        ("dwPacketNumber", wintypes.DWORD),
        ("Gamepad", XINPUT_GAMEPAD),
    ]


def _normalize_axis(raw_value: int) -> float:
    return max(-1.0, raw_value / 32767.0)


class XInputBackend:
    """Zero-dependency Windows XInput backend via ctypes."""

    _DLL_CANDIDATES = ("xinput1_4.dll", "xinput1_3.dll", "xinput9_1_0.dll")

    def __init__(self, poll_reconnect_ms: int = 750) -> None:
        if sys.platform != "win32":
            raise BackendUnavailableError("XInput is only supported on Windows")

        self._dll = None
        self._dll_name = ""
        for candidate in self._DLL_CANDIDATES:
            try:
                dll = ctypes.WinDLL(candidate)
                self._dll = dll
                self._dll_name = candidate
                break
            except OSError:
                continue

        if self._dll is None:
            raise BackendUnavailableError("No XInput DLL (1_4, 1_3, 9_1_0) could be loaded")

        self._get_state = self._dll.XInputGetState
        self._get_state.argtypes = [wintypes.DWORD, ctypes.POINTER(XINPUT_STATE)]
        self._get_state.restype = wintypes.DWORD

        self.name = f"xinput:{self._dll_name}"
        self._reconnect_ns = max(100, poll_reconnect_ms) * 1_000_000
        self._disconnected_until_ns: dict[int, int] = {}

    def poll(self, controller_index: int, now_ns: int = 0) -> GamepadState:
        if now_ns and controller_index in self._disconnected_until_ns:
            if now_ns < self._disconnected_until_ns[controller_index]:
                return GamepadState(connected=False, backend_name=self.name)

        state = XINPUT_STATE()
        res = int(self._get_state(controller_index, ctypes.byref(state)))
        if res == ERROR_SUCCESS:
            self._disconnected_until_ns.pop(controller_index, None)
            gp = state.Gamepad
            return GamepadState(
                connected=True,
                packet_number=int(state.dwPacketNumber),
                buttons=Button(int(gp.wButtons) & 0xF3FF),
                left_trigger=gp.bLeftTrigger / 255.0,
                right_trigger=gp.bRightTrigger / 255.0,
                left_x=_normalize_axis(int(gp.sThumbLX)),
                left_y=_normalize_axis(int(gp.sThumbLY)),
                right_x=_normalize_axis(int(gp.sThumbRX)),
                right_y=_normalize_axis(int(gp.sThumbRY)),
                backend_name=self.name,
            )

        if res == ERROR_DEVICE_NOT_CONNECTED and now_ns:
            self._disconnected_until_ns[controller_index] = now_ns + self._reconnect_ns

        return GamepadState(connected=False, backend_name=self.name)

    def close(self) -> None:
        self._disconnected_until_ns.clear()
