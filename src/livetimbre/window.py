"""Open the compact timbre window and keep it above other apps."""

from __future__ import annotations

import ctypes
import os
import subprocess
import time
import webbrowser
from ctypes import wintypes
from pathlib import Path

COMPACT_TITLE = "LiveTimbre 小窗"
_HWND_TOPMOST = wintypes.HWND(-1)
_SWP_NOMOVE = 0x0002
_SWP_NOSIZE = 0x0001
_SWP_SHOWWINDOW = 0x0040
_GWL_EXSTYLE = -20
_WS_EX_TOPMOST = 0x00000008

_USER32 = ctypes.windll.user32


def open_compact(port: int) -> dict:
    existing = find_window(COMPACT_TITLE)
    if existing:
        pin(existing)
        _USER32.ShowWindow(existing, 9)
        _USER32.SetForegroundWindow(existing)
        return {"message": "小窗已经在最前面", "topmost": is_topmost(existing)}
    url = f"http://127.0.0.1:{port}/compact"
    edge = _edge_path()
    if edge is None:
        webbrowser.open(url)
        return {"message": "系统浏览器打开了小窗。这个窗口不能保证一直在最前面。", "topmost": False}
    subprocess.Popen(
        [str(edge), f"--app={url}", "--window-size=380,560", "--window-position=48,48"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    hwnd = _wait_for(COMPACT_TITLE, 4.0)
    if not hwnd:
        return {"message": "小窗已打开，但没有找到它来置顶。", "topmost": False}
    pin(hwnd)
    return {"message": "小窗已置顶。直播时可以留在画面上。", "topmost": is_topmost(hwnd)}


def find_window(title: str) -> int:
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _lparam):
        if not _USER32.IsWindowVisible(hwnd):
            return True
        length = _USER32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        _USER32.GetWindowTextW(hwnd, buffer, length + 1)
        if title in buffer.value:
            found.append(int(hwnd))
            return False
        return True

    _USER32.EnumWindows(visit, 0)
    return found[0] if found else 0


def pin(hwnd: int) -> None:
    _USER32.SetWindowPos(hwnd, _HWND_TOPMOST, 0, 0, 0, 0, _SWP_NOMOVE | _SWP_NOSIZE | _SWP_SHOWWINDOW)


def is_topmost(hwnd: int) -> bool:
    if not hwnd:
        return False
    style = _USER32.GetWindowLongPtrW(hwnd, _GWL_EXSTYLE)
    return bool(style & _WS_EX_TOPMOST)


def _wait_for(title: str, seconds: float) -> int:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        hwnd = find_window(title)
        if hwnd:
            return hwnd
        time.sleep(0.1)
    return 0


def _edge_path() -> Path | None:
    for key in ("PROGRAMFILES", "PROGRAMFILES(X86)"):
        root = os.environ.get(key)
        if not root:
            continue
        edge = Path(root) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
        if edge.exists():
            return edge
    return None


def _configure() -> None:
    _USER32.EnumWindows.argtypes = [ctypes.c_void_p, wintypes.LPARAM]
    _USER32.EnumWindows.restype = wintypes.BOOL
    _USER32.IsWindowVisible.argtypes = [wintypes.HWND]
    _USER32.IsWindowVisible.restype = wintypes.BOOL
    _USER32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _USER32.GetWindowTextLengthW.restype = ctypes.c_int
    _USER32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _USER32.GetWindowTextW.restype = ctypes.c_int
    _USER32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    _USER32.SetWindowPos.restype = wintypes.BOOL
    _USER32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    _USER32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    _USER32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _USER32.ShowWindow.restype = wintypes.BOOL
    _USER32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _USER32.SetForegroundWindow.restype = wintypes.BOOL


_configure()
