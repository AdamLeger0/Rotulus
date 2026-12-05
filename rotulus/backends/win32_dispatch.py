"""Win32 SendInput dispatcher with x64-safe structs, scan codes, and release tracking."""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

from rotulus.config import EXTENDED_VKS
from rotulus.types import ROTULUS_EXTRA_INFO

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

ERROR_ACCESS_DENIED = 5


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _anonymous_ = ("_union",)
    _fields_ = [
        ("type", wintypes.DWORD),
        ("_union", _INPUT_UNION),
    ]


class Win32SendInputDispatcher:
    """Dispatches tagged Win32 keyboard/mouse events and tracks held inputs."""

    _MOUSE_FLAGS: dict[str, tuple[int, int]] = {
        "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
        "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
        "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
    }

    def __init__(self, use_scancodes: bool = True) -> None:
        if sys.platform != "win32":
            raise RuntimeError("Win32SendInputDispatcher requires Windows")
        self.use_scancodes = use_scancodes
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
        self._user32.SendInput.restype = wintypes.UINT
        self._user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
        self._user32.MapVirtualKeyW.restype = wintypes.UINT
        self._user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        self._user32.GetSystemMetrics.restype = ctypes.c_int

        self._pressed_keys: set[int] = set()
        self._pressed_mouse: set[str] = set()
        self._uipi_blocked = False

    @property
    def uipi_blocked(self) -> bool:
        return self._uipi_blocked

    def _send(self, *items: INPUT) -> None:
        if not items:
            return
        arr = (INPUT * len(items))(*items)
        sent = int(self._user32.SendInput(len(items), arr, ctypes.sizeof(INPUT)))
        if sent == 0 and ctypes.get_last_error() == ERROR_ACCESS_DENIED:
            self._uipi_blocked = True

    def _make_key_input(self, vk: int, pressed: bool) -> INPUT:
        flags = 0 if pressed else KEYEVENTF_KEYUP
        if vk in EXTENDED_VKS:
            flags |= KEYEVENTF_EXTENDEDKEY

        scan = int(self._user32.MapVirtualKeyW(vk, 0)) if self.use_scancodes else 0
        if scan > 0:
            flags |= KEYEVENTF_SCANCODE
            ki = KEYBDINPUT(wVk=0, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=ROTULUS_EXTRA_INFO)
        else:
            ki = KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=ROTULUS_EXTRA_INFO)
        return INPUT(type=INPUT_KEYBOARD, ki=ki)

    def set_key(self, vk: int, pressed: bool) -> None:
        if pressed:
            if vk in self._pressed_keys:
                return
            self._pressed_keys.add(vk)
            self._send(self._make_key_input(vk, True))
        else:
            if vk not in self._pressed_keys:
                return
            self._pressed_keys.remove(vk)
            self._send(self._make_key_input(vk, False))

    def set_mouse_button(self, button: str, pressed: bool) -> None:
        down_flag, up_flag = self._MOUSE_FLAGS[button]
        if pressed:
            if button in self._pressed_mouse:
                return
            self._pressed_mouse.add(button)
            mi = MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=down_flag, time=0, dwExtraInfo=ROTULUS_EXTRA_INFO)
            self._send(INPUT(type=INPUT_MOUSE, mi=mi))
        else:
            if button not in self._pressed_mouse:
                return
            self._pressed_mouse.remove(button)
            mi = MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=up_flag, time=0, dwExtraInfo=ROTULUS_EXTRA_INFO)
            self._send(INPUT(type=INPUT_MOUSE, mi=mi))

    def move_mouse_relative(self, dx: int, dy: int) -> None:
        if dx == 0 and dy == 0:
            return
        mi = MOUSEINPUT(dx=dx, dy=dy, mouseData=0, dwFlags=MOUSEEVENTF_MOVE, time=0, dwExtraInfo=ROTULUS_EXTRA_INFO)
        self._send(INPUT(type=INPUT_MOUSE, mi=mi))

    def move_mouse_absolute(self, x: int, y: int) -> None:
        vx = self._user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
        vy = self._user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        vw = max(1, self._user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
        vh = max(1, self._user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
        norm_x = int(round(((x - vx) * 65535.0) / max(1, vw - 1)))
        norm_y = int(round(((y - vy) * 65535.0) / max(1, vh - 1)))
        norm_x = max(0, min(65535, norm_x))
        norm_y = max(0, min(65535, norm_y))
        mi = MOUSEINPUT(
            dx=norm_x,
            dy=norm_y,
            mouseData=0,
            dwFlags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
            time=0,
            dwExtraInfo=ROTULUS_EXTRA_INFO,
        )
        self._send(INPUT(type=INPUT_MOUSE, mi=mi))

    def scroll_wheel(self, delta: int) -> None:
        if delta == 0:
            return
        mi = MOUSEINPUT(
            dx=0,
            dy=0,
            mouseData=ctypes.c_uint32(delta).value,
            dwFlags=MOUSEEVENTF_WHEEL,
            time=0,
            dwExtraInfo=ROTULUS_EXTRA_INFO,
        )
        self._send(INPUT(type=INPUT_MOUSE, mi=mi))

    def release_all(self) -> None:
        items: list[INPUT] = []
        for vk in sorted(self._pressed_keys):
            items.append(self._make_key_input(vk, False))
        self._pressed_keys.clear()

        for button in sorted(self._pressed_mouse):
            _, up_flag = self._MOUSE_FLAGS[button]
            items.append(
                INPUT(
                    type=INPUT_MOUSE,
                    mi=MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=up_flag, time=0, dwExtraInfo=ROTULUS_EXTRA_INFO),
                )
            )
        self._pressed_mouse.clear()

        if items:
            self._send(*items)

    def active_keys(self) -> set[int]:
        return set(self._pressed_keys)

    def active_mouse_buttons(self) -> set[str]:
        return set(self._pressed_mouse)
