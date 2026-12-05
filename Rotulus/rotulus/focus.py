"""Foreground window scoping, chat/menu focus guard, and local-player isolation."""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from rotulus.config import ControllerConfig, resolve_vk
from rotulus.types import BindingChord, ControlMode, GamepadState, WindowInfo, parse_binding_expr


class WindowProbe(Protocol):
    """Abstraction over OS window/cursor/key inspection for testability."""

    def get_foreground_window(self) -> WindowInfo | None:
        ...

    def is_vk_down(self, vk: int) -> bool:
        ...

    def get_running_process_names(self) -> set[str]:
        ...

    def get_last_input_tick_ms(self) -> int | None:
        ...


class Win32WindowProbe:
    """Read-only Win32 foreground window, cursor, and process probe."""

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    TH32CS_SNAPPROCESS = 0x00000002

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("Win32WindowProbe requires Windows")
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._configure_signatures()

    def _configure_signatures(self) -> None:
        class RECT(ctypes.Structure):
            _fields_ = [
                ("left", ctypes.c_long),
                ("top", ctypes.c_long),
                ("right", ctypes.c_long),
                ("bottom", ctypes.c_long),
            ]

        class POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

        class CURSORINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("flags", wintypes.DWORD),
                ("hCursor", wintypes.HANDLE),
                ("ptScreenPos", POINT),
            ]

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

        self._RECT = RECT
        self._POINT = POINT
        self._CURSORINFO = CURSORINFO
        self._LASTINPUTINFO = LASTINPUTINFO

        self._user32.GetForegroundWindow.restype = wintypes.HWND
        self._user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self._user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        self._user32.IsIconic.argtypes = [wintypes.HWND]
        self._user32.IsIconic.restype = wintypes.BOOL
        self._user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        self._user32.GetWindowTextLengthW.restype = ctypes.c_int
        self._user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        self._user32.GetWindowTextW.restype = ctypes.c_int
        self._user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
        self._user32.GetClientRect.restype = wintypes.BOOL
        self._user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(POINT)]
        self._user32.ClientToScreen.restype = wintypes.BOOL
        self._user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
        self._user32.GetCursorPos.restype = wintypes.BOOL
        self._user32.GetCursorInfo.argtypes = [ctypes.POINTER(CURSORINFO)]
        self._user32.GetCursorInfo.restype = wintypes.BOOL
        self._user32.GetClipCursor.argtypes = [ctypes.POINTER(RECT)]
        self._user32.GetClipCursor.restype = wintypes.BOOL
        self._user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        self._user32.GetAsyncKeyState.restype = ctypes.c_short
        self._user32.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
        self._user32.GetLastInputInfo.restype = wintypes.BOOL

        self._kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self._kernel32.OpenProcess.restype = wintypes.HANDLE
        self._kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        self._kernel32.CloseHandle.restype = wintypes.BOOL
        self._kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        self._kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL

    def _process_name_for_pid(self, pid: int) -> str:
        if pid <= 0:
            return ""
        handle = self._kernel32.OpenProcess(self.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return ""
        try:
            buf_len = wintypes.DWORD(512)
            buf = ctypes.create_unicode_buffer(buf_len.value)
            if self._kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_len)):
                return Path(buf.value).name
            return ""
        finally:
            self._kernel32.CloseHandle(handle)

    def get_foreground_window(self) -> WindowInfo | None:
        hwnd = self._user32.GetForegroundWindow()
        if not hwnd:
            return None

        pid_val = wintypes.DWORD(0)
        self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_val))
        pid = int(pid_val.value)
        proc_name = self._process_name_for_pid(pid)

        title_len = self._user32.GetWindowTextLengthW(hwnd)
        title = ""
        if title_len > 0:
            title_buf = ctypes.create_unicode_buffer(title_len + 1)
            self._user32.GetWindowTextW(hwnd, title_buf, title_len + 1)
            title = title_buf.value

        is_iconic = bool(self._user32.IsIconic(hwnd))
        crect = self._RECT()
        client_rect = (0, 0, 0, 0)
        if self._user32.GetClientRect(hwnd, ctypes.byref(crect)):
            top_left = self._POINT(crect.left, crect.top)
            bot_right = self._POINT(crect.right, crect.bottom)
            self._user32.ClientToScreen(hwnd, ctypes.byref(top_left))
            self._user32.ClientToScreen(hwnd, ctypes.byref(bot_right))
            client_rect = (top_left.x, top_left.y, bot_right.x, bot_right.y)

        pt = self._POINT()
        cursor_pos = (0, 0)
        if self._user32.GetCursorPos(ctypes.byref(pt)):
            cursor_pos = (int(pt.x), int(pt.y))

        cinfo = self._CURSORINFO()
        cinfo.cbSize = ctypes.sizeof(self._CURSORINFO)
        cursor_visible = True
        if self._user32.GetCursorInfo(ctypes.byref(cinfo)):
            cursor_visible = bool(cinfo.flags & 0x00000001)

        clip_rect = self._RECT()
        cursor_clipped = False
        if self._user32.GetClipCursor(ctypes.byref(clip_rect)):
            # Unclipped cursors cover the entire virtual screen; clipped cursors are narrower.
            clip_w = clip_rect.right - clip_rect.left
            clip_h = clip_rect.bottom - clip_rect.top
            win_w = client_rect[2] - client_rect[0]
            win_h = client_rect[3] - client_rect[1]
            if win_w > 0 and win_h > 0:
                cursor_clipped = clip_w <= win_w + 16 and clip_h <= win_h + 16

        return WindowInfo(
            hwnd=int(hwnd),
            pid=pid,
            process_name=proc_name,
            title=title,
            is_iconic=is_iconic,
            client_rect=client_rect,
            cursor_pos=cursor_pos,
            cursor_visible=cursor_visible,
            cursor_clipped=cursor_clipped,
        )

    def is_vk_down(self, vk: int) -> bool:
        return bool(self._user32.GetAsyncKeyState(vk) & 0x8000)

    def get_running_process_names(self) -> set[str]:
        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", ctypes.c_wchar * 260),
            ]

        snap = self._kernel32.CreateToolhelp32Snapshot(self.TH32CS_SNAPPROCESS, 0)
        if snap == wintypes.HANDLE(-1).value or not snap:
            return set()
        names: set[str] = set()
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            if self._kernel32.Process32FirstW(snap, ctypes.byref(entry)):
                while True:
                    names.add(str(entry.szExeFile))
                    if not self._kernel32.Process32NextW(snap, ctypes.byref(entry)):
                        break
        finally:
            self._kernel32.CloseHandle(snap)
        return names

    def get_last_input_tick_ms(self) -> int | None:
        info = self._LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(self._LASTINPUTINFO)
        if self._user32.GetLastInputInfo(ctypes.byref(info)):
            return int(info.dwTime)
        return None


@dataclass(frozen=True, slots=True)
class FocusDecision:
    mode: ControlMode
    window: WindowInfo | None
    should_release_all: bool
    reason: str


class FocusManager:
    """Enforces local-player window scoping, attach delay, chat pause, and UI mode."""

    def __init__(self, cfg: ControllerConfig) -> None:
        self.cfg = cfg
        self._target_names = {name.lower() for name in cfg.target.process_names}
        self._excluded_names = {name.lower() for name in cfg.target.excluded_process_names}
        self._attach_delay_ns = cfg.target.attach_delay_ms * 1_000_000

        self._chat_open_vks = [resolve_vk(k) for k in cfg.focus.chat_open_keys]
        self._chat_close_vks = [resolve_vk(k) for k in cfg.focus.chat_close_keys]
        self._prev_vk_down: dict[int, bool] = {}

        self._toggle_combat_chord = parse_binding_expr(cfg.bindings.gameplay.toggle_combat)
        self._inventory_chord = parse_binding_expr(cfg.bindings.gameplay.inventory)
        self._exit_ui_chord = parse_binding_expr(cfg.bindings.ui.exit_ui_mode)
        self._suspend_chord = parse_binding_expr(cfg.bindings.gameplay.suspend_chord)

        self._prev_toggle_combat = False
        self._prev_inventory = False
        self._prev_exit_ui = False
        self._prev_suspend = False

        self._active_hwnd: int | None = None
        self._hwnd_first_seen_ns: int = 0
        self._gameplay_mode: ControlMode = ControlMode.GAMEPLAY_EXPLORATION
        self._ui_active: bool = False
        self._chat_suspended: bool = False
        self._manual_suspended: bool = False
        self._last_mode: ControlMode = ControlMode.SUSPENDED_FOCUS

    @staticmethod
    def _chord_down(chord: BindingChord, state: GamepadState) -> bool:
        if not state.connected:
            return False
        if chord.buttons and (state.buttons & chord.buttons) != chord.buttons:
            return False
        if "LT" in chord.triggers and state.left_trigger < 0.5:
            return False
        if "RT" in chord.triggers and state.right_trigger < 0.5:
            return False
        return True

    def _vk_rising(self, probe: WindowProbe, vk: int) -> bool:
        down = probe.is_vk_down(vk)
        prev = self._prev_vk_down.get(vk, False)
        self._prev_vk_down[vk] = down
        return down and not prev

    def _is_target_window(self, window: WindowInfo | None) -> tuple[bool, str]:
        if window is None:
            return (False, "no_foreground_window")
        proc = window.process_name.lower()
        if proc in self._excluded_names:
            return (False, f"excluded_process:{window.process_name}")
        if self.cfg.focus.require_foreground and proc not in self._target_names:
            return (False, f"foreign_process:{window.process_name}")
        if window.is_iconic:
            return (False, "window_minimized")
        if window.client_width <= 0 or window.client_height <= 0:
            return (False, "zero_client_area")
        return (True, "ok")

    def evaluate(
        self,
        probe: WindowProbe,
        state: GamepadState,
        now_ns: int,
        dedup_yielded: bool = False,
    ) -> FocusDecision:
        window = probe.get_foreground_window()
        ok, reason = self._is_target_window(window)

        if not ok or window is None:
            self._active_hwnd = None
            self._hwnd_first_seen_ns = 0
            self._chat_suspended = False
            self._prev_vk_down.clear()
            should_release = self.cfg.focus.release_all_on_focus_loss and not self._last_mode.is_suspended
            self._last_mode = ControlMode.SUSPENDED_FOCUS
            return FocusDecision(
                mode=ControlMode.SUSPENDED_FOCUS,
                window=window,
                should_release_all=should_release,
                reason=reason,
            )

        if window.hwnd != self._active_hwnd:
            self._active_hwnd = window.hwnd
            self._hwnd_first_seen_ns = now_ns
            self._chat_suspended = False
            self._prev_vk_down.clear()

        if now_ns - self._hwnd_first_seen_ns < self._attach_delay_ns:
            self._last_mode = ControlMode.SUSPENDED_FOCUS
            return FocusDecision(
                mode=ControlMode.SUSPENDED_FOCUS,
                window=window,
                should_release_all=False,
                reason="attach_delay_pending",
            )

        # Manual suspend chord toggle (e.g., BACK + START)
        suspend_down = self._chord_down(self._suspend_chord, state)
        if suspend_down and not self._prev_suspend:
            self._manual_suspended = not self._manual_suspended
        self._prev_suspend = suspend_down

        if self._manual_suspended:
            should_release = not self._last_mode.is_suspended
            self._last_mode = ControlMode.SUSPENDED_MANUAL
            return FocusDecision(
                mode=ControlMode.SUSPENDED_MANUAL,
                window=window,
                should_release_all=should_release,
                reason="manual_suspend_toggle",
            )

        if dedup_yielded:
            should_release = not self._last_mode.is_suspended
            self._last_mode = ControlMode.YIELDED_DEDUP
            return FocusDecision(
                mode=ControlMode.YIELDED_DEDUP,
                window=window,
                should_release_all=should_release,
                reason="dedup_yielded_to_external_input",
            )

        # Chat key suspension (e.g., Return / T opens co-op chat; Return / Escape closes it)
        if self.cfg.focus.suspend_on_chat_keys:
            if not self._chat_suspended:
                if any(self._vk_rising(probe, vk) for vk in self._chat_open_vks):
                    self._chat_suspended = True
                    # Prime close keys so the opening key press doesn't immediately close on same tick.
                    for vk in self._chat_close_vks:
                        self._prev_vk_down[vk] = probe.is_vk_down(vk)
                    should_release = not self._last_mode.is_suspended
                    self._last_mode = ControlMode.SUSPENDED_CHAT
                    return FocusDecision(
                        mode=ControlMode.SUSPENDED_CHAT,
                        window=window,
                        should_release_all=should_release,
                        reason="chat_opened",
                    )
            else:
                if any(self._vk_rising(probe, vk) for vk in self._chat_close_vks):
                    self._chat_suspended = False
                    for vk in self._chat_open_vks:
                        self._prev_vk_down[vk] = probe.is_vk_down(vk)
                else:
                    self._last_mode = ControlMode.SUSPENDED_CHAT
                    return FocusDecision(
                        mode=ControlMode.SUSPENDED_CHAT,
                        window=window,
                        should_release_all=False,
                        reason="chat_active",
                    )

        # Toggle combat/exploration mode on rising edge of toggle_combat button
        toggle_down = self._chord_down(self._toggle_combat_chord, state)
        if toggle_down and not self._prev_toggle_combat and not self._ui_active:
            if self._gameplay_mode == ControlMode.GAMEPLAY_EXPLORATION:
                self._gameplay_mode = ControlMode.GAMEPLAY_COMBAT
            else:
                self._gameplay_mode = ControlMode.GAMEPLAY_EXPLORATION
        self._prev_toggle_combat = toggle_down

        # Enter/exit UI cursor mode on falling edge of inventory/exit_ui button
        # so Exanima receives the discrete key press+release before mode switches.
        inv_down = self._chord_down(self._inventory_chord, state)
        exit_ui_down = self._chord_down(self._exit_ui_chord, state)
        if self.cfg.focus.auto_ui_mode_on_inventory:
            if not self._ui_active:
                if not inv_down and self._prev_inventory:
                    self._ui_active = True
            else:
                if not exit_ui_down and self._prev_exit_ui:
                    self._ui_active = False
        self._prev_inventory = inv_down
        self._prev_exit_ui = exit_ui_down

        if self._ui_active or (self.cfg.focus.auto_ui_mode_on_unclipped_cursor and not window.cursor_clipped):
            self._last_mode = ControlMode.UI_CURSOR
            return FocusDecision(
                mode=ControlMode.UI_CURSOR,
                window=window,
                should_release_all=False,
                reason="ui_cursor_active",
            )

        self._last_mode = self._gameplay_mode
        return FocusDecision(
            mode=self._gameplay_mode,
            window=window,
            should_release_all=False,
            reason="gameplay_active",
        )
