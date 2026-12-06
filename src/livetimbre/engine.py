"""Microphone in, processed audio out. Monitor can use a second playback device."""

from __future__ import annotations

import queue
import threading

import numpy as np

from livetimbre.presets import Timbre
from livetimbre.processor import BLOCK_SIZE, SAMPLE_RATE, VoiceProcessor
from livetimbre import wasapi


class AudioEngine:
    def __init__(self, sample_rate: int = SAMPLE_RATE, block_size: int = BLOCK_SIZE):
        self.sample_rate = sample_rate
        self.block_size = block_size
        self.processor = VoiceProcessor(sample_rate)
        self.timbre = Timbre(name="原声")
        self.input_device: int | None = None
        self.output_device: int | None = None
        self.monitor_device: int | None = None
        self.monitor_level = 1.0
        self._monitor_gain = 1.0
        self.running = False
        self.last_error = ""
        self.input_rms = 0.0
        self.output_rms = 0.0
        self.hostapi = "WASAPI"
        self.io_latency_ms = 0.0
        self._lock = threading.Lock()
        self._run = threading.Event()
        self._worker: threading.Thread | None = None
        self._in_q: queue.Queue | None = None
        self._input: wasapi.WasapiInput | None = None
        self._output: wasapi.WasapiOutput | None = None
        self._monitor: wasapi.WasapiOutput | None = None

    def list_devices(self) -> list[dict]:
        return wasapi.list_devices()

    def set_profile(self, profile: str) -> str:
        with self._lock:
            return self.processor.set_profile(profile)

    def set_timbre(self, timbre: Timbre) -> None:
        with self._lock:
            self.timbre = timbre

    def current_timbre(self) -> Timbre:
        with self._lock:
            return self.timbre

    def start(self, input_device: int | None, output_device: int | None, monitor_device: int | None) -> None:
        if self.running:
            self.stop()
        self.input_device = input_device
        self.output_device = output_device
        self.monitor_device = monitor_device
        self._monitor_gain = self.monitor_level
        self.last_error = ""
        self.processor.reset()
        self._in_q = queue.Queue(maxsize=2)
        separate_monitor = monitor_device is not None and monitor_device != output_device
        self._run.set()
        try:
            self._output = wasapi.WasapiOutput(output_device, self.sample_rate, self.block_size)
            self._output.start()
            if separate_monitor:
                self._monitor = wasapi.WasapiOutput(monitor_device, self.sample_rate, self.block_size)
                self._monitor.start()
            assert self._in_q is not None
            self._input = wasapi.WasapiInput(input_device, self.sample_rate, self.block_size, self._in_q)
            self._input.start()
            monitor_ms = self._monitor.latency_ms if self._monitor is not None else 0.0
            self.io_latency_ms = round(self._input.latency_ms + max(self._output.latency_ms, monitor_ms), 1)
        except Exception as exc:
            self.stop()
            self.last_error = str(exc)
            raise
        self._worker = threading.Thread(target=self._loop, name="livetimbre-audio", daemon=True)
        self._worker.start()
        self.running = True

    def stop(self) -> None:
        self._run.clear()
        for endpoint in (self._input, self._output, self._monitor):
            if endpoint is not None:
                try:
                    endpoint.stop()
                except Exception:
                    pass
        self._input = None
        self._output = None
        self._monitor = None
        self.running = False
        self.input_rms = 0.0
        self.output_rms = 0.0

    def _loop(self) -> None:
        assert self._in_q is not None
        while self._run.is_set():
            try:
                block = self._in_q.get(timeout=0.2)
            except queue.Empty:
                continue
            self.input_rms = _rms(block)
            output = None
            monitor = None
            level = self.monitor_level
            try:
                # The lock covers the processor so a profile change cannot free the stretcher mid-block.
                with self._lock:
                    timbre = self.timbre
                    output = self._output
                    monitor = self._monitor
                    level = self.monitor_level
                    processed = self.processor.process(block, timbre)
            except Exception as exc:
                self.last_error = str(exc)
                processed = np.zeros(self.block_size, dtype=np.float32)
            if processed.shape[0] != self.block_size:
                processed = _fit(processed, self.block_size)
            self.output_rms = _rms(processed)
            if output is not None:
                output.write(processed)
            if monitor is not None:
                heard = scale_block(processed, self._monitor_gain, level)
                self._monitor_gain = level
                monitor.write(heard)
            else:
                self._monitor_gain = level

    def set_monitor_level(self, level: float) -> float:
        clamped = float(np.clip(level, 0.0, 1.0))
        with self._lock:
            self.monitor_level = clamped
        return clamped

    def set_monitor(self, monitor_device: int | None) -> None:
        with self._lock:
            previous = self._monitor
            self._monitor = None
            self.monitor_device = monitor_device
        if previous is not None:
            previous.stop()
        if not self.running or monitor_device is None or monitor_device == self.output_device:
            return
        opened = wasapi.WasapiOutput(monitor_device, self.sample_rate, self.block_size)
        opened.start()
        with self._lock:
            self._monitor = opened


def scale_block(samples: np.ndarray, start: float, end: float) -> np.ndarray:
    """Fade one block from start to end. Full level returns the same array."""
    if samples.size == 0:
        return samples
    if abs(start - 1.0) < 1e-4 and abs(end - 1.0) < 1e-4:
        return samples
    if abs(start - end) < 1e-4:
        if abs(end) < 1e-4:
            return np.zeros_like(samples)
        return np.asarray(samples * end, dtype=np.float32)
    ramp = np.linspace(start, end, samples.shape[0], dtype=np.float32)
    return samples * ramp


def _rms(samples: np.ndarray) -> float:
    if samples.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))


def _fit(samples: np.ndarray, length: int) -> np.ndarray:
    if samples.shape[0] > length:
        return samples[:length]
    return np.pad(samples, (0, length - samples.shape[0])).astype(np.float32)
