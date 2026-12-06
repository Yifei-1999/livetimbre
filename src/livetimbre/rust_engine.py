"""Load the Rust pitch/formant library when it has been built."""

from __future__ import annotations

from ctypes import CDLL, POINTER, c_float, c_size_t, c_uint32, c_void_p
from pathlib import Path

import numpy as np

_DLL: CDLL | None = None
_LOAD_ERROR = ""


def engine_status() -> str:
    _load()
    if _DLL is not None:
        return "rust"
    return _LOAD_ERROR or "python"


class RustStretch:
    def __init__(self, sample_rate: int):
        dll = _load()
        if dll is None:
            raise OSError(_LOAD_ERROR or "没有找到 Rust 引擎")
        self._dll = dll
        self.handle = dll.lt_create(c_uint32(sample_rate))
        if not self.handle:
            raise OSError("Rust 引擎没有创建成功")
        # The Python delay probe sizes itself from fft_size. Stretch latency is the real group delay.
        self._read_latency()

    def reset(self) -> None:
        self._dll.lt_reset(self.handle)
        self._read_latency()

    def set_profile(self, profile: str) -> None:
        setter = getattr(self._dll, "lt_set_profile", None)
        if setter is None:
            return
        setter(self.handle, c_uint32(1 if profile == "speech" else 0))
        self._read_latency()

    def _read_latency(self) -> None:
        self.latency = int(self._dll.lt_latency(self.handle))
        self.fft_size = max(self.latency, 1024)

    def process(self, samples: np.ndarray, semitones: float, formant: float) -> np.ndarray:
        block = np.ascontiguousarray(samples, dtype=np.float32).reshape(-1)
        output = np.empty_like(block)
        self._dll.lt_process(
            self.handle,
            block.ctypes.data_as(POINTER(c_float)),
            output.ctypes.data_as(POINTER(c_float)),
            c_size_t(block.size),
            c_float(semitones),
            c_float(formant),
        )
        return output.astype(np.float64, copy=False)

    def stretch(self, samples: np.ndarray, output_length: int, semitones: float, formant: float) -> np.ndarray:
        block = np.ascontiguousarray(samples, dtype=np.float32).reshape(-1)
        output = np.empty(int(output_length), dtype=np.float32)
        if block.size == 0 or output.size == 0:
            return output.astype(np.float64, copy=False)
        stretch = getattr(self._dll, "lt_process_stretch", None)
        if stretch is None:
            return self.process(block, semitones, formant)
        stretch(
            self.handle,
            block.ctypes.data_as(POINTER(c_float)),
            c_size_t(block.size),
            output.ctypes.data_as(POINTER(c_float)),
            c_size_t(output.size),
            c_float(semitones),
            c_float(formant),
        )
        return output.astype(np.float64, copy=False)

    def __del__(self) -> None:
        handle = getattr(self, "handle", None)
        dll = getattr(self, "_dll", None)
        if handle and dll is not None:
            dll.lt_destroy(handle)
            self.handle = None


class RustDenoiser:
    """One RNNoise state. Samples are denoised in frames of `frame_size`."""

    def __init__(self):
        dll = _load()
        if dll is None or getattr(dll, "lt_denoise_create", None) is None:
            raise OSError(_LOAD_ERROR or "这个引擎还没有降噪")
        self._dll = dll
        self.frame_size = int(dll.lt_denoise_frame_size())
        self.handle = dll.lt_denoise_create()
        if not self.handle:
            raise OSError("降噪没有创建成功")

    def reset(self) -> None:
        self._dll.lt_denoise_destroy(self.handle)
        self.handle = self._dll.lt_denoise_create()
        if not self.handle:
            raise OSError("降噪没有创建成功")

    def process(self, samples: np.ndarray) -> np.ndarray:
        block = np.ascontiguousarray(samples, dtype=np.float32).reshape(-1)
        if block.size < self.frame_size:
            return np.empty(self.frame_size, dtype=np.float32)
        output = np.empty(block.size, dtype=np.float32)
        self._dll.lt_denoise_process(
            self.handle,
            block.ctypes.data_as(POINTER(c_float)),
            output.ctypes.data_as(POINTER(c_float)),
            c_size_t(block.size),
        )
        return output.astype(np.float64, copy=False)

    def __del__(self) -> None:
        handle = getattr(self, "handle", None)
        dll = getattr(self, "_dll", None)
        if handle and dll is not None:
            dll.lt_denoise_destroy(handle)
            self.handle = None


def _load() -> CDLL | None:
    global _DLL, _LOAD_ERROR
    if _DLL is not None:
        return _DLL
    path = _dll_path()
    if path is None:
        _LOAD_ERROR = "还没有编译 engine/，音高仍用 Python 相位声码器"
        return None
    dll = CDLL(str(path))
    dll.lt_create.argtypes = [c_uint32]
    dll.lt_create.restype = c_void_p
    dll.lt_destroy.argtypes = [c_void_p]
    dll.lt_reset.argtypes = [c_void_p]
    dll.lt_latency.argtypes = [c_void_p]
    dll.lt_latency.restype = c_uint32
    dll.lt_process.argtypes = [
        c_void_p,
        POINTER(c_float),
        POINTER(c_float),
        c_size_t,
        c_float,
        c_float,
    ]
    if hasattr(dll, "lt_set_profile"):
        dll.lt_set_profile.argtypes = [c_void_p, c_uint32]
    else:
        dll.lt_set_profile = None
    if hasattr(dll, "lt_process_stretch"):
        dll.lt_process_stretch.argtypes = [
            c_void_p,
            POINTER(c_float),
            c_size_t,
            POINTER(c_float),
            c_size_t,
            c_float,
            c_float,
        ]
    else:
        dll.lt_process_stretch = None
    if hasattr(dll, "lt_denoise_create"):
        dll.lt_denoise_create.argtypes = []
        dll.lt_denoise_create.restype = c_void_p
        dll.lt_denoise_destroy.argtypes = [c_void_p]
        dll.lt_denoise_frame_size.argtypes = []
        dll.lt_denoise_frame_size.restype = c_uint32
        dll.lt_denoise_process.argtypes = [c_void_p, POINTER(c_float), POINTER(c_float), c_size_t]
    else:
        dll.lt_denoise_create = None
    _DLL = dll
    _LOAD_ERROR = ""
    return dll


def _dll_path() -> Path | None:
    root = Path(__file__).resolve().parents[2]
    for name in ("release", "debug"):
        path = root / "engine" / "target" / name / "livetimbre_dsp.dll"
        if path.exists():
            return path
    return None
