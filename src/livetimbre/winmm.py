"""Windows waveform audio (winmm). Numpy is the only dependency."""

from __future__ import annotations

import ctypes
import queue
import threading
from ctypes import wintypes

import numpy as np

_WINMM = ctypes.windll.winmm
_WAVE_MAPPER = 0xFFFFFFFF
_CALLBACK_FUNCTION = 0x00030000
_WIM_DATA = 0x03C0
_WOM_DONE = 0x03BD
_WAVE_FORMAT_PCM = 1
_OUTPUT_ID_BASE = 10000
# Two queued blocks each way. Four blocks pushed the mouth-to-ear time past 100 ms.
_BUFFER_COUNT = 2

_IN_PROC = ctypes.WINFUNCTYPE(
    None, ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t
)
_OUT_PROC = _IN_PROC


class WAVEFORMATEX(ctypes.Structure):
    _fields_ = [
        ("wFormatTag", wintypes.WORD),
        ("nChannels", wintypes.WORD),
        ("nSamplesPerSec", wintypes.DWORD),
        ("nAvgBytesPerSec", wintypes.DWORD),
        ("nBlockAlign", wintypes.WORD),
        ("wBitsPerSample", wintypes.WORD),
        ("cbSize", wintypes.WORD),
    ]


class WAVEHDR(ctypes.Structure):
    _fields_ = [
        ("lpData", ctypes.c_void_p),
        ("dwBufferLength", wintypes.DWORD),
        ("dwBytesRecorded", wintypes.DWORD),
        ("dwUser", ctypes.c_size_t),
        ("dwFlags", wintypes.DWORD),
        ("dwLoops", wintypes.DWORD),
        ("lpNext", ctypes.c_void_p),
        ("reserved", ctypes.c_size_t),
    ]


class WAVEINCAPS(ctypes.Structure):
    _fields_ = [
        ("wMid", wintypes.WORD),
        ("wPid", wintypes.WORD),
        ("vDriverVersion", wintypes.UINT),
        ("szPname", wintypes.WCHAR * 32),
        ("dwFormats", wintypes.DWORD),
        ("wChannels", wintypes.WORD),
        ("wReserved1", wintypes.WORD),
    ]


class WAVEOUTCAPS(ctypes.Structure):
    _fields_ = [
        ("wMid", wintypes.WORD),
        ("wPid", wintypes.WORD),
        ("vDriverVersion", wintypes.UINT),
        ("szPname", wintypes.WCHAR * 32),
        ("dwFormats", wintypes.DWORD),
        ("wChannels", wintypes.WORD),
        ("wReserved1", wintypes.WORD),
        ("dwSupport", wintypes.DWORD),
    ]


def list_devices() -> list[dict]:
    devices = []
    for index in range(_WINMM.waveInGetNumDevs()):
        caps = WAVEINCAPS()
        if _WINMM.waveInGetDevCapsW(index, ctypes.byref(caps), ctypes.sizeof(caps)) != 0:
            continue
        devices.append(
            {
                "id": index,
                "name": caps.szPname,
                "inputs": max(1, int(caps.wChannels)),
                "outputs": 0,
                "defaultSampleRate": 48000.0,
                "hostapi": "WinMM",
                "defaultInput": False,
                "defaultOutput": False,
            }
        )
    for index in range(_WINMM.waveOutGetNumDevs()):
        caps = WAVEOUTCAPS()
        if _WINMM.waveOutGetDevCapsW(index, ctypes.byref(caps), ctypes.sizeof(caps)) != 0:
            continue
        devices.append(
            {
                "id": _OUTPUT_ID_BASE + index,
                "name": caps.szPname,
                "inputs": 0,
                "outputs": max(1, int(caps.wChannels)),
                "defaultSampleRate": 48000.0,
                "hostapi": "WinMM",
                "defaultInput": False,
                "defaultOutput": False,
            }
        )
    return devices


class WaveInput:
    def __init__(self, device: int | None, sample_rate: int, block_size: int, target: queue.Queue):
        self.device = device
        self.sample_rate = sample_rate
        self.block_size = block_size
        self.target = target
        self._handle = ctypes.c_void_p()
        self._headers: list[WAVEHDR] = []
        self._buffers: list[ctypes.Array] = []
        self._callback = _IN_PROC(self._on_data)
        self._alive = False

    def start(self) -> None:
        fmt = _pcm_format(self.sample_rate, channels=1)
        _check(
            _WINMM.waveInOpen(
                ctypes.byref(self._handle),
                _device_id(self.device),
                ctypes.byref(fmt),
                ctypes.cast(self._callback, ctypes.c_void_p),
                0,
                _CALLBACK_FUNCTION,
            ),
            "打开麦克风",
            output=False,
        )
        self._alive = True
        for _ in range(_BUFFER_COUNT):
            header, buffer = _blank_header(self.block_size * 2)
            self._headers.append(header)
            self._buffers.append(buffer)
            self._prepare_and_add(header)
        _check(_WINMM.waveInStart(self._handle), "开始采集", output=False)

    def stop(self) -> None:
        self._alive = False
        if not self._handle:
            return
        _WINMM.waveInReset(self._handle)
        _WINMM.waveInStop(self._handle)
        for header in self._headers:
            _WINMM.waveInUnprepareHeader(self._handle, ctypes.byref(header), ctypes.sizeof(header))
        _WINMM.waveInClose(self._handle)
        self._handle = ctypes.c_void_p()
        self._headers.clear()
        self._buffers.clear()

    def _prepare_and_add(self, header: WAVEHDR) -> None:
        _check(
            _WINMM.waveInPrepareHeader(self._handle, ctypes.byref(header), ctypes.sizeof(header)),
            "准备采集缓冲",
            output=False,
        )
        _check(
            _WINMM.waveInAddBuffer(self._handle, ctypes.byref(header), ctypes.sizeof(header)),
            "提交采集缓冲",
            output=False,
        )

    def _on_data(self, handle, message, instance, param1, param2) -> None:
        if message != _WIM_DATA or not self._alive:
            return
        try:
            header = ctypes.cast(param1, ctypes.POINTER(WAVEHDR)).contents
            count = int(header.dwBytesRecorded) // 2
            if count == self.block_size:
                raw = ctypes.string_at(header.lpData, count * 2)
                samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                _offer(self.target, np.ascontiguousarray(samples))
            if self._alive:
                _WINMM.waveInAddBuffer(self._handle, ctypes.c_void_p(param1), ctypes.sizeof(WAVEHDR))
        except Exception:
            return


class WaveOutput:
    def __init__(self, device: int | None, sample_rate: int, block_size: int):
        self.device = None if device is None else device - _OUTPUT_ID_BASE
        self.sample_rate = sample_rate
        self.block_size = block_size
        self._handle = ctypes.c_void_p()
        self._headers: list[WAVEHDR] = []
        self._buffers: list[ctypes.Array] = []
        self._free: queue.Queue[int] = queue.Queue()
        self._callback = _OUT_PROC(self._on_done)
        self._alive = False
        self._lock = threading.Lock()

    def start(self) -> None:
        fmt = _pcm_format(self.sample_rate, channels=2)
        _check(
            _WINMM.waveOutOpen(
                ctypes.byref(self._handle),
                _device_id(self.device),
                ctypes.byref(fmt),
                ctypes.cast(self._callback, ctypes.c_void_p),
                0,
                _CALLBACK_FUNCTION,
            ),
            "打开输出",
            output=True,
        )
        self._alive = True
        for index in range(_BUFFER_COUNT):
            header, buffer = _blank_header(self.block_size * 2 * 2)
            header.dwUser = index
            self._headers.append(header)
            self._buffers.append(buffer)
            _check(
                _WINMM.waveOutPrepareHeader(self._handle, ctypes.byref(header), ctypes.sizeof(header)),
                "准备播放缓冲",
                output=True,
            )
            self._free.put(index)

    def write(self, block: np.ndarray) -> None:
        if not self._alive:
            return
        try:
            index = self._free.get(timeout=0.2)
        except queue.Empty:
            return
        mono = np.asarray(block, dtype=np.float32).reshape(-1)
        if mono.shape[0] != self.block_size:
            self._free.put(index)
            return
        pcm = np.clip(mono, -1.0, 1.0)
        stereo = np.empty(self.block_size * 2, dtype=np.int16)
        channel = (pcm * 32767.0).astype(np.int16)
        stereo[0::2] = channel
        stereo[1::2] = channel
        ctypes.memmove(self._buffers[index], stereo.ctypes.data, stereo.nbytes)
        header = self._headers[index]
        header.dwBufferLength = stereo.nbytes
        header.dwBytesRecorded = stereo.nbytes
        code = _WINMM.waveOutWrite(self._handle, ctypes.byref(header), ctypes.sizeof(header))
        if code != 0:
            self._free.put(index)

    def stop(self) -> None:
        self._alive = False
        if not self._handle:
            return
        _WINMM.waveOutReset(self._handle)
        for header in self._headers:
            _WINMM.waveOutUnprepareHeader(self._handle, ctypes.byref(header), ctypes.sizeof(header))
        _WINMM.waveOutClose(self._handle)
        self._handle = ctypes.c_void_p()
        self._headers.clear()
        self._buffers.clear()

    def _on_done(self, handle, message, instance, param1, param2) -> None:
        if message != _WOM_DONE or not self._alive:
            return
        try:
            header = ctypes.cast(param1, ctypes.POINTER(WAVEHDR)).contents
            self._free.put(int(header.dwUser))
        except Exception:
            return


def _pcm_format(sample_rate: int, channels: int) -> WAVEFORMATEX:
    fmt = WAVEFORMATEX()
    fmt.wFormatTag = _WAVE_FORMAT_PCM
    fmt.nChannels = channels
    fmt.nSamplesPerSec = sample_rate
    fmt.wBitsPerSample = 16
    fmt.nBlockAlign = channels * 2
    fmt.nAvgBytesPerSec = sample_rate * fmt.nBlockAlign
    fmt.cbSize = 0
    return fmt


def _blank_header(nbytes: int) -> tuple[WAVEHDR, ctypes.Array]:
    buffer = (ctypes.c_byte * nbytes)()
    header = WAVEHDR()
    header.lpData = ctypes.cast(buffer, ctypes.c_void_p)
    header.dwBufferLength = nbytes
    return header, buffer


def _device_id(device: int | None) -> int:
    if device is None:
        return _WAVE_MAPPER
    return int(device)


def _check(code: int, action: str, output: bool) -> None:
    if code == 0:
        return
    text = ctypes.create_unicode_buffer(256)
    reader = _WINMM.waveOutGetErrorTextW if output else _WINMM.waveInGetErrorTextW
    reader(code, text, 256)
    detail = text.value or f"错误码 {code}"
    raise RuntimeError(f"{action}失败：{detail}")


def _offer(target: queue.Queue, block: np.ndarray) -> None:
    if target.full():
        try:
            target.get_nowait()
        except queue.Empty:
            pass
    try:
        target.put_nowait(block)
    except queue.Full:
        pass


def _configure_prototypes() -> None:
    _WINMM.waveInOpen.argtypes = [
        ctypes.POINTER(ctypes.c_void_p),
        wintypes.UINT,
        ctypes.POINTER(WAVEFORMATEX),
        ctypes.c_void_p,
        ctypes.c_size_t,
        wintypes.DWORD,
    ]
    _WINMM.waveOutOpen.argtypes = _WINMM.waveInOpen.argtypes
    _WINMM.waveInOpen.restype = wintypes.UINT
    _WINMM.waveOutOpen.restype = wintypes.UINT
    for name in (
        "waveInPrepareHeader",
        "waveInUnprepareHeader",
        "waveInAddBuffer",
        "waveOutPrepareHeader",
        "waveOutUnprepareHeader",
        "waveOutWrite",
    ):
        getattr(_WINMM, name).argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
        getattr(_WINMM, name).restype = wintypes.UINT
    for name in ("waveInStart", "waveInStop", "waveInReset", "waveInClose", "waveOutReset", "waveOutClose"):
        getattr(_WINMM, name).argtypes = [ctypes.c_void_p]
        getattr(_WINMM, name).restype = wintypes.UINT


_configure_prototypes()
