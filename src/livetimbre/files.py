"""Turn a whole wav recording into another wav with the current parametric timbre.

The file is read and written on this machine. Video is not part of the product.
"""

from __future__ import annotations

import io
import wave

import numpy as np

from livetimbre.presets import Timbre
from livetimbre.processor import PROFILE_SPEECH, SAMPLE_RATE, VoiceProcessor

MAX_WAV_BYTES = 40_000_000
MAX_SECONDS = 15 * 60


def process_recording(data: bytes, timbre: Timbre, profile: str = "live") -> bytes:
    if len(data) > MAX_WAV_BYTES:
        raise ValueError("请选一段小于 40 MB 的 wav")
    audio, rate = read_wav(data)
    audio = _resample(audio, rate, SAMPLE_RATE)
    if audio.size > SAMPLE_RATE * MAX_SECONDS:
        raise ValueError("一段录音最长 15 分钟")
    processor = VoiceProcessor()
    if profile == PROFILE_SPEECH:
        processor.set_profile(PROFILE_SPEECH)
    rendered = processor.render(audio, timbre)
    return write_wav(rendered)


def read_wav(data: bytes) -> tuple[np.ndarray, int]:
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("请选 wav 文件")
    audio_format, channels, rate, bits, frames = _wav_chunks(data)
    if channels not in (1, 2):
        raise ValueError("只处理单声道或立体声 wav")
    if rate < 8_000 or rate > 96_000:
        raise ValueError("采样率需要在 8000 到 96000 Hz")
    if not frames:
        raise ValueError("这个 wav 里没有声音")
    audio = _decode(frames, audio_format, bits)
    if channels == 2:
        if audio.shape[0] % 2:
            audio = audio[:-1]
        audio = audio.reshape(-1, 2).mean(axis=1)
    return np.ascontiguousarray(audio, dtype=np.float64), rate


def write_wav(samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> bytes:
    clipped = np.clip(np.asarray(samples, dtype=np.float64).reshape(-1), -1.0, 1.0)
    pcm = (clipped * 32767.0).astype("<i2").tobytes()
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(pcm)
    return buffer.getvalue()


def _resample(samples: np.ndarray, source_rate: int, target_rate: int) -> np.ndarray:
    if source_rate == target_rate or samples.size == 0:
        return samples
    target = max(1, int(round(samples.shape[0] * target_rate / source_rate)))
    positions = np.linspace(0.0, samples.shape[0] - 1, target)
    return np.interp(positions, np.arange(samples.shape[0], dtype=np.float64), samples).astype(np.float64)


def _wav_chunks(data: bytes) -> tuple[int, int, int, int, bytes]:
    offset = 12
    fmt = b""
    frames = b""
    while offset + 8 <= len(data):
        tag = data[offset : offset + 4]
        size = int.from_bytes(data[offset + 4 : offset + 8], "little")
        body = data[offset + 8 : offset + 8 + size]
        if tag == b"fmt ":
            fmt = body
        elif tag == b"data":
            frames = body
            break
        offset += 8 + size + (size & 1)
    if len(fmt) < 16:
        raise ValueError("这个 wav 不完整")
    audio_format = int.from_bytes(fmt[0:2], "little")
    channels = int.from_bytes(fmt[2:4], "little")
    rate = int.from_bytes(fmt[4:8], "little")
    bits = int.from_bytes(fmt[14:16], "little")
    if audio_format == 65534 and len(fmt) >= 26:
        audio_format = int.from_bytes(fmt[24:26], "little")
    return audio_format, channels, rate, bits, frames


def _decode(frames: bytes, audio_format: int, bits: int) -> np.ndarray:
    if audio_format == 1 and bits == 16:
        return np.frombuffer(frames, dtype="<i2").astype(np.float64) / 32768.0
    if audio_format == 1 and bits == 24:
        raw = np.frombuffer(frames, dtype=np.uint8)
        usable = raw[: raw.shape[0] // 3 * 3].reshape(-1, 3)
        value = usable[:, 0].astype(np.int32) | (usable[:, 1].astype(np.int32) << 8) | (usable[:, 2].astype(np.int32) << 16)
        signed = np.where(value >= 0x800000, value - 0x1000000, value)
        return signed.astype(np.float64) / 8388608.0
    if audio_format == 1 and bits == 32:
        return np.frombuffer(frames, dtype="<i4").astype(np.float64) / 2147483648.0
    if audio_format == 3 and bits == 32:
        return np.frombuffer(frames, dtype="<f4").astype(np.float64)
    raise ValueError("只处理 16 位、24 位 PCM 或 32 位 wav")
