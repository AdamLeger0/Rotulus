"""Single-instance Win32 mutex guard for Rotulus sidecar processes."""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

DEFAULT_MUTEX_NAME = r"Local\RotulusSidecarMutex"
ERROR_ALREADY_EXISTS = 183
SYNCHRONIZE = 0x00100000


def _load_kernel32() -> ctypes.WinDLL:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.OpenMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    return kernel32


class SingleInstanceGuard:
    """Process-scoped named mutex guard preventing duplicate active sidecars."""

    def __init__(self, name: str = DEFAULT_MUTEX_NAME) -> None:
        self.name = name
        self._handle: int | None = None
        self._acquired = False
        self._kernel32: ctypes.WinDLL | None = _load_kernel32() if sys.platform == "win32" else None

    @property
    def acquired(self) -> bool:
        return self._acquired

    def acquire(self) -> bool:
        """Attempt to acquire the named mutex; return False if already held."""
        if self._acquired:
            return True

        if sys.platform != "win32" or self._kernel32 is None:
            self._acquired = True
            return True

        ctypes.set_last_error(0)
        handle = self._kernel32.CreateMutexW(None, False, self.name)
        last_err = ctypes.get_last_error()
        if not handle:
            # Fail open so an unexpected Win32 handle error never blocks gameplay.
            self._acquired = True
            return True

        if last_err == ERROR_ALREADY_EXISTS:
            self._kernel32.CloseHandle(handle)
            self._handle = None
            self._acquired = False
            return False

        self._handle = int(handle)
        self._acquired = True
        return True

    def release(self) -> None:
        """Release the named mutex if held by this instance."""
        if self._handle is not None and self._kernel32 is not None:
            self._kernel32.CloseHandle(wintypes.HANDLE(self._handle))
        self._handle = None
        self._acquired = False

    def __enter__(self) -> bool:
        return self.acquire()

    def __exit__(self, _exc_type: object, _exc: object, _tb: object) -> None:
        self.release()


def is_another_instance_running(name: str = DEFAULT_MUTEX_NAME) -> bool:
    """Return True if another process currently holds the named Rotulus mutex."""
    if sys.platform != "win32":
        return False

    kernel32 = _load_kernel32()
    handle = kernel32.OpenMutexW(SYNCHRONIZE, False, name)
    if handle:
        kernel32.CloseHandle(handle)
        return True
    return False
