"""Play a short probe and time how long the microphone takes to hear it."""

from __future__ import annotations

import queue
import time

import numpy as np

from livetimbre.processor import BLOCK_SIZE, SAMPLE_RATE
from livetimbre.wasapi import WasapiInput, WasapiOutput, list_devices


def make_probe(sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    duration = 0.06
    count = int(sample_rate * duration)
    times = np.arange(count) / sample_rate
    start_hz, end_hz = 500.0, 3500.0
    phase = 2.0 * np.pi * start_hz * duration / np.log(end_hz / start_hz) * ((end_hz / start_hz) ** (times / duration) - 1.0)
    window = np.hanning(count)
    return (np.sin(phase) * window * 0.16).astype(np.float32)


def find_delay_ms(recorded: np.ndarray, probe: np.ndarray, sample_rate: int = SAMPLE_RATE) -> tuple[float | None, float]:
    heard = np.asarray(recorded, dtype=np.float64).reshape(-1)
    needle = np.asarray(probe, dtype=np.float64).reshape(-1)
    if heard.size < needle.size + 8 or needle.size == 0:
        return None, 0.0
    scores = np.abs(np.correlate(heard, needle, mode="valid"))
    peak_at = int(np.argmax(scores))
    peak = float(scores[peak_at])
    floor = float(np.percentile(scores, 95))
    confidence = peak / floor if floor > 1e-9 else 0.0
    if peak <= 0.0 or confidence < 6.0:
        return None, confidence
    return peak_at / float(sample_rate) * 1000.0, confidence


def measure_loopback(
    input_device: int | None,
    output_device: int | None,
    algorithm_ms: float,
    sample_rate: int = SAMPLE_RATE,
    block_size: int = BLOCK_SIZE,
) -> dict:
    list_devices()
    probe = make_probe(sample_rate)
    captured: queue.Queue = queue.Queue()
    tapped: queue.Queue = queue.Queue()
    incoming = WasapiInput(input_device, sample_rate, block_size, captured)
    loop = WasapiInput(output_device, sample_rate, block_size, tapped, loopback=True)
    outgoing = WasapiOutput(output_device, sample_rate, block_size)
    pieces: list[np.ndarray] = []
    engine_pieces: list[np.ndarray] = []
    try:
        outgoing.start()
        incoming.start()
        try:
            loop.start()
        except OSError:
            loop = None
        _play(outgoing, np.zeros(block_size * 2, dtype=np.float32), block_size, sample_rate, captured, [], tapped)
        _drain(captured)
        _drain(tapped)
        _play(outgoing, probe, block_size, sample_rate, captured, pieces, tapped, engine_pieces)
        _play(outgoing, np.zeros(block_size * 30, dtype=np.float32), block_size, sample_rate, captured, pieces, tapped, engine_pieces)
    finally:
        incoming.stop()
        if loop is not None:
            loop.stop()
        outgoing.stop()
    recorded = np.concatenate(pieces) if pieces else np.zeros(0, dtype=np.float32)
    delay_ms, confidence = find_delay_ms(recorded, probe, sample_rate)
    engine_recorded = np.concatenate(engine_pieces) if engine_pieces else np.zeros(0, dtype=np.float32)
    engine_ms, _engine_confidence = find_delay_ms(engine_recorded, probe, sample_rate)
    if delay_ms is None:
        return {
            "heard": False,
            "confidence": round(confidence, 1),
            "detail": "麦克风没有收回测试音。耳返要选正在出声的喇叭或耳机，再测一次。",
        }
    loop_ms = round(delay_ms, 1)
    total_ms = round(delay_ms + algorithm_ms, 1)
    engine_text = f"Windows 缓冲 {round(engine_ms, 1)} ms，" if engine_ms is not None else ""
    hardware_ms = None if engine_ms is None else round(max(0.0, delay_ms - engine_ms), 1)
    hardware_text = f"声卡和空气 {hardware_ms} ms，" if hardware_ms is not None else ""
    return {
        "heard": True,
        "loopMs": loop_ms,
        "engineMs": None if engine_ms is None else round(engine_ms, 1),
        "hardwareMs": hardware_ms,
        "algorithmMs": round(algorithm_ms, 1),
        "mouthToEarMs": total_ms,
        "confidence": round(confidence, 1),
        "detail": f"嘴到耳大约 {total_ms} ms。算法 {round(algorithm_ms, 1)} ms，{engine_text}{hardware_text}".rstrip("，") + "。",
    }


def _play(
    output: WasapiOutput,
    samples: np.ndarray,
    block_size: int,
    sample_rate: int,
    captured: queue.Queue,
    into: list[np.ndarray],
    tapped: queue.Queue | None = None,
    engine_into: list[np.ndarray] | None = None,
) -> None:
    for chunk in _blocks(samples, block_size):
        output.write(chunk)
        time.sleep(block_size / sample_rate)
        into.extend(_drain(captured))
        if tapped is not None and engine_into is not None:
            engine_into.extend(_drain(tapped))


def _blocks(samples: np.ndarray, block_size: int) -> list[np.ndarray]:
    audio = np.asarray(samples, dtype=np.float32).reshape(-1)
    if audio.size % block_size:
        audio = np.pad(audio, (0, block_size - audio.size % block_size))
    return [audio[start : start + block_size] for start in range(0, audio.size, block_size)]


def _drain(captured: queue.Queue) -> list[np.ndarray]:
    blocks = []
    while True:
        try:
            blocks.append(captured.get_nowait())
        except queue.Empty:
            return blocks
