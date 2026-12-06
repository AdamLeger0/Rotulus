"""Zero-dependency Windows WinMM + RawInput HID gamepad backend (Switch, DualSense, D-Input)."""

from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

from rotulus.backends.base import BackendUnavailableError
from rotulus.types import Button, GamepadState

JOY_RETURNALL = 0x000000FF
JOYERR_NOERROR = 0

JOYCAPS_HASZ = 0x0001
JOYCAPS_HASR = 0x0002
JOYCAPS_HASU = 0x0004
JOYCAPS_HASV = 0x0008
JOYCAPS_HASPOV = 0x0010

RIM_TYPEHID = 2
RIDI_DEVICEINFO = 0x2000000B
HID_USAGE_PAGE_GENERIC = 0x0001
HID_USAGE_GENERIC_JOYSTICK = 0x0004
HID_USAGE_GENERIC_GAMEPAD = 0x0005

# HID gamepads using Switch/Sony face-button ordering (Bit0=West/Y-or-Square, Bit1=South/B-or-Cross, ...)
_SWITCH_SONY_VIDS = frozenset({0x20D6, 0x057E, 0x0F0D, 0x0E6F, 0x054C, 0x2DC8})

_SWITCH_SONY_BUTTON_BITS: tuple[tuple[int, Button], ...] = (
    (0, Button.X),
    (1, Button.A),
    (2, Button.B),
    (3, Button.Y),
    (4, Button.LB),
    (5, Button.RB),
    (8, Button.BACK),
    (9, Button.START),
    (10, Button.LEFT_THUMB),
    (11, Button.RIGHT_THUMB),
)

_GENERIC_DINPUT_BUTTON_BITS: tuple[tuple[int, Button], ...] = (
    (0, Button.A),
    (1, Button.B),
    (2, Button.X),
    (3, Button.Y),
    (4, Button.LB),
    (5, Button.RB),
    (8, Button.BACK),
    (9, Button.START),
    (10, Button.LEFT_THUMB),
    (11, Button.RIGHT_THUMB),
)


class JOYINFOEX(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("dwXpos", wintypes.DWORD),
        ("dwYpos", wintypes.DWORD),
        ("dwZpos", wintypes.DWORD),
        ("dwRpos", wintypes.DWORD),
        ("dwUpos", wintypes.DWORD),
        ("dwVpos", wintypes.DWORD),
        ("dwButtons", wintypes.DWORD),
        ("dwButtonNumber", wintypes.DWORD),
        ("dwPOV", wintypes.DWORD),
        ("dwReserved1", wintypes.DWORD),
        ("dwReserved2", wintypes.DWORD),
    ]


class JOYCAPSW(ctypes.Structure):
    _fields_ = [
        ("wMid", wintypes.WORD),
        ("wPid", wintypes.WORD),
        ("szPname", wintypes.WCHAR * 32),
        ("wXmin", wintypes.UINT),
        ("wXmax", wintypes.UINT),
        ("wYmin", wintypes.UINT),
        ("wYmax", wintypes.UINT),
        ("wZmin", wintypes.UINT),
        ("wZmax", wintypes.UINT),
        ("wNumButtons", wintypes.UINT),
        ("wPeriodMin", wintypes.UINT),
        ("wPeriodMax", wintypes.UINT),
        ("wRmin", wintypes.UINT),
        ("wRmax", wintypes.UINT),
        ("wUmin", wintypes.UINT),
        ("wUmax", wintypes.UINT),
        ("wVmin", wintypes.UINT),
        ("wVmax", wintypes.UINT),
        ("wCaps", wintypes.UINT),
        ("wMaxAxes", wintypes.UINT),
        ("wNumAxes", wintypes.UINT),
        ("wMaxButtons", wintypes.UINT),
        ("szRegKey", wintypes.WCHAR * 32),
        ("szOEMVxD", wintypes.WCHAR * 260),
    ]


class RAWINPUTDEVICELIST(ctypes.Structure):
    _fields_ = [
        ("hDevice", wintypes.HANDLE),
        ("dwType", wintypes.DWORD),
    ]


class RID_DEVICE_INFO_KEYBOARD(ctypes.Structure):
    _fields_ = [
        ("dwType", wintypes.DWORD),
        ("dwSubType", wintypes.DWORD),
        ("dwKeyboardMode", wintypes.DWORD),
        ("dwNumberOfFunctionKeys", wintypes.DWORD),
        ("dwNumberOfIndicators", wintypes.DWORD),
        ("dwNumberOfKeysTotal", wintypes.DWORD),
    ]


class RID_DEVICE_INFO_HID(ctypes.Structure):
    _fields_ = [
        ("dwVendorId", wintypes.DWORD),
        ("dwProductId", wintypes.DWORD),
        ("dwVersionNumber", wintypes.DWORD),
        ("usUsagePage", wintypes.USHORT),
        ("usUsage", wintypes.USHORT),
    ]


class _RID_DEVICE_INFO_UNION(ctypes.Union):
    _fields_ = [
        ("keyboard", RID_DEVICE_INFO_KEYBOARD),
        ("hid", RID_DEVICE_INFO_HID),
    ]


class RID_DEVICE_INFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("dwType", wintypes.DWORD),
        ("u", _RID_DEVICE_INFO_UNION),
    ]


@dataclass(frozen=True, slots=True)
class WinMMDeviceInfo:
    slot: int
    vid: int
    pid: int
    num_axes: int
    num_buttons: int
    caps: int
    x_min: int
    x_max: int
    y_min: int
    y_max: int
    z_min: int
    z_max: int
    r_min: int
    r_max: int
    u_min: int
    u_max: int
    v_min: int
    v_max: int


def _load_system_winmm() -> ctypes.WinDLL:
    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    sys_winmm = Path(system_root) / "System32" / "winmm.dll"
    try:
        if sys_winmm.is_file():
            return ctypes.WinDLL(str(sys_winmm))
        return ctypes.WinDLL("winmm")
    except OSError as exc:
        raise BackendUnavailableError(f"Could not load system winmm.dll: {exc}") from exc


def discover_hid_gamepad_vid_pids() -> tuple[set[tuple[int, int]], set[tuple[int, int]]]:
    """Inspect RawInput HID devices to separate Gamepads (Usage 5) from Joysticks (Usage 4)."""
    gamepads: set[tuple[int, int]] = set()
    joysticks: set[tuple[int, int]] = set()
    if sys.platform != "win32":
        return gamepads, joysticks

    try:
        user32 = ctypes.WinDLL("user32")
        user32.GetRawInputDeviceList.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.UINT), wintypes.UINT]
        user32.GetRawInputDeviceList.restype = wintypes.UINT
        user32.GetRawInputDeviceInfoW.argtypes = [wintypes.HANDLE, wintypes.UINT, ctypes.c_void_p, ctypes.POINTER(wintypes.UINT)]
        user32.GetRawInputDeviceInfoW.restype = wintypes.UINT

        count = wintypes.UINT(0)
        if user32.GetRawInputDeviceList(None, ctypes.byref(count), ctypes.sizeof(RAWINPUTDEVICELIST)) == 0xFFFFFFFF:
            return gamepads, joysticks
        if count.value == 0:
            return gamepads, joysticks

        devices = (RAWINPUTDEVICELIST * count.value)()
        written = user32.GetRawInputDeviceList(devices, ctypes.byref(count), ctypes.sizeof(RAWINPUTDEVICELIST))
        if written == 0xFFFFFFFF:
            return gamepads, joysticks

        for dev in devices[:written]:
            if dev.dwType != RIM_TYPEHID:
                continue
            info = RID_DEVICE_INFO()
            info.cbSize = ctypes.sizeof(RID_DEVICE_INFO)
            sz = wintypes.UINT(ctypes.sizeof(RID_DEVICE_INFO))
            rc = user32.GetRawInputDeviceInfoW(dev.hDevice, RIDI_DEVICEINFO, ctypes.byref(info), ctypes.byref(sz))
            if rc == 0xFFFFFFFF or rc == 0:
                continue
            hid = info.u.hid
            if hid.usUsagePage != HID_USAGE_PAGE_GENERIC:
                continue
            key = (int(hid.dwVendorId), int(hid.dwProductId))
            if hid.usUsage == HID_USAGE_GENERIC_GAMEPAD:
                gamepads.add(key)
            elif hid.usUsage == HID_USAGE_GENERIC_JOYSTICK:
                joysticks.add(key)
    except Exception:
        return set(), set()

    return gamepads, joysticks


def rank_winmm_devices(
    devices: list[WinMMDeviceInfo],
    hid_gamepads: set[tuple[int, int]],
    hid_joysticks: set[tuple[int, int]],
) -> list[WinMMDeviceInfo]:
    """Sort connected WinMM devices so real HID gamepads precede flight sticks/HOTAS."""

    def _priority(dev: WinMMDeviceInfo) -> tuple[int, int]:
        key = (dev.vid, dev.pid)
        if key in hid_gamepads:
            return (0, dev.slot)
        if key not in hid_joysticks and 4 <= dev.num_axes <= 8 and 8 <= dev.num_buttons <= 20:
            return (1, dev.slot)
        return (2, dev.slot)

    return sorted(devices, key=_priority)


def normalize_winmm_axis(value: int, min_val: int, max_val: int, invert: bool = False) -> float:
    """Normalize a WinMM unsigned axis [min_val..max_val] to [-1.0, 1.0]."""
    span = max_val - min_val
    if span <= 0:
        return 0.0
    norm = ((value - min_val) / span) * 2.0 - 1.0
    if abs(norm) < 1e-4:
        norm = 0.0
    if invert:
        norm = -norm
    return max(-1.0, min(1.0, norm))


def _normalize_trigger_axis(value: int, min_val: int, max_val: int) -> float:
    span = max_val - min_val
    if span <= 0:
        return 0.0
    return max(0.0, min(1.0, (value - min_val) / span))


def pov_to_dpad(pov_hundredths: int) -> Button:
    """Convert WinMM dwPOV (hundredths of a degree, 65535=centered) to D-Pad flags."""
    if pov_hundredths >= 36000:
        return Button.NONE
    deg = pov_hundredths / 100.0
    flags = Button.NONE
    if deg >= 337.5 or deg <= 22.5:
        flags |= Button.DPAD_UP
    elif deg < 67.5:
        flags |= Button.DPAD_UP | Button.DPAD_RIGHT
    elif deg <= 112.5:
        flags |= Button.DPAD_RIGHT
    elif deg < 157.5:
        flags |= Button.DPAD_DOWN | Button.DPAD_RIGHT
    elif deg <= 202.5:
        flags |= Button.DPAD_DOWN
    elif deg < 247.5:
        flags |= Button.DPAD_DOWN | Button.DPAD_LEFT
    elif deg <= 292.5:
        flags |= Button.DPAD_LEFT
    else:
        flags |= Button.DPAD_UP | Button.DPAD_LEFT
    return flags


def map_winmm_buttons_and_triggers(
    vid: int,
    raw_buttons: int,
    caps: int,
    u_pos: int,
    u_min: int,
    u_max: int,
    v_pos: int,
    v_min: int,
    v_max: int,
) -> tuple[Button, float, float]:
    """Map DirectInput/Switch/Sony WinMM button bits and optional analog triggers."""
    table = _SWITCH_SONY_BUTTON_BITS if vid in _SWITCH_SONY_VIDS else _GENERIC_DINPUT_BUTTON_BITS
    buttons = Button.NONE
    for bit_idx, btn_flag in table:
        if raw_buttons & (1 << bit_idx):
            buttons |= btn_flag

    lt = 1.0 if (raw_buttons & (1 << 6)) else 0.0
    rt = 1.0 if (raw_buttons & (1 << 7)) else 0.0

    if (caps & JOYCAPS_HASU) and (caps & JOYCAPS_HASV):
        lt = max(lt, _normalize_trigger_axis(u_pos, u_min, u_max))
        rt = max(rt, _normalize_trigger_axis(v_pos, v_min, v_max))

    return buttons, lt, rt


class WinMMGamepadBackend:
    """Zero-dependency Windows WinMM joystick/gamepad backend with RawInput ranking."""

    def __init__(self, poll_reconnect_ms: int = 750) -> None:
        if sys.platform != "win32":
            raise BackendUnavailableError("WinMMGamepadBackend is only supported on Windows")

        self._winmm = _load_system_winmm()
        self._winmm.joyGetNumDevs.argtypes = []
        self._winmm.joyGetNumDevs.restype = wintypes.UINT
        self._winmm.joyGetPosEx.argtypes = [wintypes.UINT, ctypes.POINTER(JOYINFOEX)]
        self._winmm.joyGetPosEx.restype = wintypes.UINT
        self._winmm.joyGetDevCapsW.argtypes = [wintypes.UINT, ctypes.POINTER(JOYCAPSW), wintypes.UINT]
        self._winmm.joyGetDevCapsW.restype = wintypes.UINT

        self.name = "winmm"
        self._reconnect_ns = max(100, poll_reconnect_ms) * 1_000_000
        self._next_scan_ns = 0
        self._ranked_devices: list[WinMMDeviceInfo] = []
        self._packet_counter = 0
        self._last_raw_signature: tuple[int, ...] | None = None

    def _scan_devices(self) -> list[WinMMDeviceInfo]:
        num_devs = min(int(self._winmm.joyGetNumDevs()), 16)
        found: list[WinMMDeviceInfo] = []
        for slot in range(num_devs):
            ji = JOYINFOEX(dwSize=ctypes.sizeof(JOYINFOEX), dwFlags=JOY_RETURNALL)
            if int(self._winmm.joyGetPosEx(slot, ctypes.byref(ji))) != JOYERR_NOERROR:
                continue
            caps = JOYCAPSW()
            if int(self._winmm.joyGetDevCapsW(slot, ctypes.byref(caps), ctypes.sizeof(caps))) != JOYERR_NOERROR:
                continue
            found.append(
                WinMMDeviceInfo(
                    slot=slot,
                    vid=int(caps.wMid),
                    pid=int(caps.wPid),
                    num_axes=int(caps.wNumAxes),
                    num_buttons=int(caps.wNumButtons),
                    caps=int(caps.wCaps),
                    x_min=int(caps.wXmin),
                    x_max=int(caps.wXmax),
                    y_min=int(caps.wYmin),
                    y_max=int(caps.wYmax),
                    z_min=int(caps.wZmin),
                    z_max=int(caps.wZmax),
                    r_min=int(caps.wRmin),
                    r_max=int(caps.wRmax),
                    u_min=int(caps.wUmin),
                    u_max=int(caps.wUmax),
                    v_min=int(caps.wVmin),
                    v_max=int(caps.wVmax),
                )
            )
        hid_gamepads, hid_joysticks = discover_hid_gamepad_vid_pids()
        return rank_winmm_devices(found, hid_gamepads, hid_joysticks)

    def poll(self, controller_index: int, now_ns: int = 0) -> GamepadState:
        if not self._ranked_devices or controller_index >= len(self._ranked_devices):
            if now_ns and now_ns < self._next_scan_ns:
                return GamepadState(connected=False, backend_name="winmm")
            self._ranked_devices = self._scan_devices()
            if now_ns:
                self._next_scan_ns = now_ns + self._reconnect_ns
            if not self._ranked_devices:
                self.name = "winmm"
                return GamepadState(connected=False, backend_name="winmm")

        if controller_index >= len(self._ranked_devices):
            self.name = "winmm"
            return GamepadState(connected=False, backend_name="winmm")

        dev = self._ranked_devices[controller_index]
        ji = JOYINFOEX(dwSize=ctypes.sizeof(JOYINFOEX), dwFlags=JOY_RETURNALL)
        rc = int(self._winmm.joyGetPosEx(dev.slot, ctypes.byref(ji)))
        if rc != JOYERR_NOERROR:
            # Rescan immediately once in case slots shifted, then throttle.
            self._ranked_devices = self._scan_devices()
            if controller_index < len(self._ranked_devices):
                dev = self._ranked_devices[controller_index]
                rc = int(self._winmm.joyGetPosEx(dev.slot, ctypes.byref(ji)))

        if rc != JOYERR_NOERROR:
            if now_ns:
                self._next_scan_ns = now_ns + self._reconnect_ns
            self._ranked_devices = []
            self.name = "winmm"
            return GamepadState(connected=False, backend_name="winmm")

        sig = (
            dev.slot,
            int(ji.dwButtons),
            int(ji.dwPOV),
            int(ji.dwXpos),
            int(ji.dwYpos),
            int(ji.dwZpos),
            int(ji.dwRpos),
            int(ji.dwUpos),
            int(ji.dwVpos),
        )
        if sig != self._last_raw_signature:
            self._packet_counter += 1
            self._last_raw_signature = sig

        lx = normalize_winmm_axis(int(ji.dwXpos), dev.x_min, dev.x_max, invert=False)
        ly = normalize_winmm_axis(int(ji.dwYpos), dev.y_min, dev.y_max, invert=True)
        rx = normalize_winmm_axis(int(ji.dwZpos), dev.z_min, dev.z_max, invert=False) if (dev.caps & JOYCAPS_HASZ) else 0.0
        ry = normalize_winmm_axis(int(ji.dwRpos), dev.r_min, dev.r_max, invert=True) if (dev.caps & JOYCAPS_HASR) else 0.0

        buttons, lt, rt = map_winmm_buttons_and_triggers(
            vid=dev.vid,
            raw_buttons=int(ji.dwButtons),
            caps=dev.caps,
            u_pos=int(ji.dwUpos),
            u_min=dev.u_min,
            u_max=dev.u_max,
            v_pos=int(ji.dwVpos),
            v_min=dev.v_min,
            v_max=dev.v_max,
        )
        if dev.caps & JOYCAPS_HASPOV:
            buttons |= pov_to_dpad(int(ji.dwPOV))

        label = f"winmm:slot{dev.slot}({dev.vid:04x}:{dev.pid:04x})"
        self.name = label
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
            backend_name=label,
        )

    def close(self) -> None:
        self._ranked_devices.clear()
        self._last_raw_signature = None
