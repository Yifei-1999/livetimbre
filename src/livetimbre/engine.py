"""Microphone in, processed audio out. Monitor can use a second playback device."""

from __future__ import annotations

import queue
import threading

import numpy as np

from livetimbre.presets import Timbre
from livetimbre.processor import BLOCK_SIZE, SAMPLE_RATE, VoiceProcessor
from livetimbre import winmm


class AudioEngine:
    def __init__(self, sample_rate: int = SAMPLE_RATE, block_size: int = BLOCK_SIZE):
        self.sample_rate = sample_rate
        self.block_size = block_size
        self.processor = VoiceProcessor(sample_rate)
        self.timbre = Timbre(name="原声")
        self.input_device: int | None = None
        self.output_device: int | None = None
        self.monitor_device: int | None = None
        self.running = False
        self.last_error = ""
        self.input_rms = 0.0
        self.output_rms = 0.0
        self._lock = threading.Lock()
        self._run = threading.Event()
        self._worker: threading.Thread | None = None
        self._in_q: queue.Queue | None = None
        self._input: winmm.WaveInput | None = None
        self._output: winmm.WaveOutput | None = None
        self._monitor: winmm.WaveOutput | None = None

    def list_devices(self) -> list[dict]:
        return winmm.list_devices()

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
        self.last_error = ""
        self.processor.reset()
        self._in_q = queue.Queue(maxsize=8)
        separate_monitor = monitor_device is not None and monitor_device != output_device
        self._run.set()
        try:
            self._output = winmm.WaveOutput(output_device, self.sample_rate, self.block_size)
            self._output.start()
            if separate_monitor:
                self._monitor = winmm.WaveOutput(monitor_device, self.sample_rate, self.block_size)
                self._monitor.start()
            assert self._in_q is not None
            self._input = winmm.WaveInput(input_device, self.sample_rate, self.block_size, self._in_q)
            self._input.start()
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
            with self._lock:
                timbre = self.timbre
            self.input_rms = _rms(block)
            try:
                processed = self.processor.process(block, timbre)
            except Exception as exc:
                self.last_error = str(exc)
                processed = np.zeros(self.block_size, dtype=np.float32)
            if processed.shape[0] != self.block_size:
                processed = _fit(processed, self.block_size)
            self.output_rms = _rms(processed)
            if self._output is not None:
                self._output.write(processed)
            if self._monitor is not None:
                self._monitor.write(processed)


def _rms(samples: np.ndarray) -> float:
    if samples.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))


def _fit(samples: np.ndarray, length: int) -> np.ndarray:
    if samples.shape[0] > length:
        return samples[:length]
    return np.pad(samples, (0, length - samples.shape[0])).astype(np.float32)
