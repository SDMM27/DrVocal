"""Instance unique : mutex Windows nomme (prefixe Local = par session utilisateur)."""
from __future__ import annotations

import sys

MUTEX_NAME = r"Local\DrVocal.SingleInstance"
ERROR_ALREADY_EXISTS = 183


def acquire_single_instance(name: str = MUTEX_NAME) -> object | None:
    """Handle du mutex (a garder vivant), ou None si une autre instance le tient. Hors Windows : toujours acquis."""
    if sys.platform != "win32":
        return object()
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.CreateMutexW(None, False, name)
    error = ctypes.get_last_error()
    if not handle:
        return object()  # echec de creation : on ne bloque pas le demarrage
    if error == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return None
    return _Handle(handle, kernel32)


class _Handle:
    """Ferme le mutex quand l'objet est libere."""

    def __init__(self, handle, kernel32) -> None:
        self._handle = handle
        self._kernel32 = kernel32

    def close(self) -> None:
        if self._handle:
            self._kernel32.CloseHandle(self._handle)
            self._handle = None

    def __del__(self) -> None:
        self.close()
