"""Global preset keys. Ctrl+Alt+1 through 9, even when the page is not focused."""

from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes

_MOD_ALT = 0x0001
_MOD_CONTROL = 0x0002
_MOD_NOREPEAT = 0x4000
_WM_HOTKEY = 0x0312
_WM_QUIT = 0x0012
_VK_1 = 0x31


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class _MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", _POINT),
    ]


class PresetHotkeys:
    def __init__(self, on_index) -> None:
        self._on_index = on_index
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self.registered = 0

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, name="livetimbre-hotkeys", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._thread_id:
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, _WM_QUIT, 0, 0)

    def _loop(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = int(kernel32.GetCurrentThreadId())
        user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        user32.RegisterHotKey.restype = wintypes.BOOL
        modifiers = _MOD_CONTROL | _MOD_ALT | _MOD_NOREPEAT
        registered: list[int] = []
        for offset in range(9):
            hotkey_id = offset + 1
            if user32.RegisterHotKey(None, hotkey_id, modifiers, _VK_1 + offset):
                registered.append(hotkey_id)
        self.registered = len(registered)
        message = _MSG()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            if message.message == _WM_HOTKEY:
                self._on_index(int(message.wParam) - 1)
        for hotkey_id in registered:
            user32.UnregisterHotKey(None, hotkey_id)
