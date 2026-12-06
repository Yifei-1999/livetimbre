"""Global preset keys. Ctrl+Alt+1 through 9, even when the page is not focused."""

from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes

_MOD_ALT = 0x0001
_MOD_CONTROL = 0x0002
_MOD_SHIFT = 0x0004
_MOD_WIN = 0x0008
_MOD_NOREPEAT = 0x4000
_MODIFIER_NAMES = {
    "ctrl": _MOD_CONTROL,
    "control": _MOD_CONTROL,
    "alt": _MOD_ALT,
    "shift": _MOD_SHIFT,
    "win": _MOD_WIN,
    "meta": _MOD_WIN,
}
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
    def __init__(self, on_index, on_name=None) -> None:
        self._on_index = on_index
        self._on_name = on_name
        self._custom: list[tuple[str, int, int]] = []
        self._names: dict[int, str] = {}
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._lock = threading.Lock()
        self.registered = 0

    def set_custom(self, chords: list[tuple[str, int, int]]) -> None:
        with self._lock:
            self._custom = list(chords)
            running = self._thread is not None
        if running:
            self.stop()
            self.start()

    def start(self) -> None:
        with self._lock:
            if self._thread is not None:
                return
            self._thread = threading.Thread(target=self._loop, name="livetimbre-hotkeys", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._lock:
            thread = self._thread
            thread_id = self._thread_id
            self._thread = None
        if thread_id:
            ctypes.windll.user32.PostThreadMessageW(thread_id, _WM_QUIT, 0, 0)
        if thread is not None:
            thread.join(timeout=2)
        self._thread_id = 0

    def _loop(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = int(kernel32.GetCurrentThreadId())
        user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        user32.RegisterHotKey.restype = wintypes.BOOL
        user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        modifiers = _MOD_CONTROL | _MOD_ALT | _MOD_NOREPEAT
        registered: list[int] = []
        names: dict[int, str] = {}
        for offset in range(9):
            hotkey_id = offset + 1
            if user32.RegisterHotKey(None, hotkey_id, modifiers, _VK_1 + offset):
                registered.append(hotkey_id)
        with self._lock:
            custom = list(self._custom)
        for index, (name, chord_modifiers, vk) in enumerate(custom):
            hotkey_id = 100 + index
            if user32.RegisterHotKey(None, hotkey_id, chord_modifiers | _MOD_NOREPEAT, vk):
                registered.append(hotkey_id)
                names[hotkey_id] = name
        self._names = names
        self.registered = len(registered)
        message = _MSG()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            if message.message != _WM_HOTKEY:
                continue
            hotkey_id = int(message.wParam)
            if hotkey_id in names:
                if self._on_name is not None:
                    self._on_name(names[hotkey_id])
                continue
            self._on_index(hotkey_id - 1)
        for hotkey_id in registered:
            user32.UnregisterHotKey(None, hotkey_id)


def normalize_hotkey(value: str) -> str:
    parsed = parse_hotkey(value)
    if parsed is None:
        return ""
    return parsed[2]


def conflicting_name(presets: list[dict], hotkey: str, name: str) -> str:
    chord = normalize_hotkey(hotkey)
    if not chord:
        return ""
    for item in presets:
        if str(item.get("name")) == name:
            continue
        if normalize_hotkey(str(item.get("hotkey", ""))) == chord:
            return str(item.get("name"))
    return ""


def custom_chords(presets: list[dict]) -> list[tuple[str, int, int]]:
    found: list[tuple[str, int, int]] = []
    seen: set[str] = set()
    for item in presets:
        parsed = parse_hotkey(str(item.get("hotkey", "")))
        if parsed is None or parsed[2] in seen:
            continue
        seen.add(parsed[2])
        found.append((str(item["name"]), parsed[0], parsed[1]))
    return found


def parse_hotkey(value: str) -> tuple[int, int, str] | None:
    text = str(value or "").strip().lower().replace(" ", "")
    if not text:
        return None
    parts = [part for part in text.split("+") if part]
    if len(parts) < 2:
        return None
    modifiers = 0
    seen: set[int] = set()
    for part in parts[:-1]:
        flag = _MODIFIER_NAMES.get(part)
        if flag is None or flag in seen:
            return None
        seen.add(flag)
        modifiers |= flag
    if modifiers & (_MOD_ALT | _MOD_CONTROL) == 0:
        return None
    vk = _virtual_key(parts[-1])
    if vk is None:
        return None
    if modifiers == (_MOD_ALT | _MOD_CONTROL) and _VK_1 <= vk <= _VK_1 + 8:
        return None
    names = []
    if modifiers & _MOD_CONTROL:
        names.append("ctrl")
    if modifiers & _MOD_ALT:
        names.append("alt")
    if modifiers & _MOD_SHIFT:
        names.append("shift")
    if modifiers & _MOD_WIN:
        names.append("win")
    names.append(parts[-1] if len(parts[-1]) > 1 else parts[-1])
    return modifiers, vk, "+".join(names)


def _virtual_key(key: str) -> int | None:
    if len(key) == 1 and "a" <= key <= "z":
        return ord(key.upper())
    if len(key) == 1 and "0" <= key <= "9":
        return ord(key)
    if key.startswith("f") and key[1:].isdigit():
        number = int(key[1:])
        if 1 <= number <= 12:
            return 0x6F + number
    return None
