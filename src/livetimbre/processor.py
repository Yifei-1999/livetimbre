"""Real-time pitch and formant processing.

Pitch shifting follows the phase-vocoder method published by Stephan Bernsee
(analysis phase deviation, bin remap, synthesis phase accumulation). Formant
is handled separately: the spectral envelope stays put while harmonics move,
unless the user sets a formant ratio of their own. This file is original code.
"""

from __future__ import annotations

import numpy as np

from livetimbre.presets import Timbre

SAMPLE_RATE = 48000
BLOCK_SIZE = 512
FFT_SIZE = 1024
HOP = 256
SPEED_MIN = 0.8
SPEED_MAX = 1.25
# Live capture and playback stay the same length, so a speed other than 1
# can only run until this much extra audio has piled up.
SPEED_DELAY_CAP_SECONDS = 0.2


class PhaseVocoder:
    def __init__(self, sample_rate: int = SAMPLE_RATE, fft_size: int = FFT_SIZE, hop: int = HOP):
        if fft_size % hop != 0:
            raise ValueError("fft_size must be a multiple of hop")
        self.sample_rate = sample_rate
        self.fft_size = fft_size
        self.hop = hop
        self.window = np.hanning(fft_size + 1)[:-1].astype(np.float64)
        self._scale = _ola_scale(self.window, hop)
        # Wide enough to follow vocal-tract shape, narrow enough to leave harmonics in the residual.
        self._envelope_width_hz = 380.0
        self.reset()

    def reset(self) -> None:
        half = self.fft_size // 2 + 1
        self._in = np.zeros(self.fft_size, dtype=np.float64)
        self._ola = np.zeros(self.fft_size, dtype=np.float64)
        self._pending = np.zeros(0, dtype=np.float64)
        self._last_phase = np.zeros(half, dtype=np.float64)
        self._synth_phase = np.zeros(half, dtype=np.float64)

    def process(self, samples: np.ndarray, semitones: float, formant: float) -> np.ndarray:
        incoming = np.asarray(samples, dtype=np.float64).reshape(-1)
        if incoming.size == 0:
            return incoming.copy()
        self._pending = np.concatenate((self._pending, incoming))
        frames = []
        while self._pending.size >= self.hop:
            hop_samples = self._pending[: self.hop]
            self._pending = self._pending[self.hop :]
            frames.append(self._frame(hop_samples, semitones, formant))
        if not frames:
            return np.zeros(0, dtype=np.float64)
        return np.concatenate(frames)

    def _frame(self, hop_samples: np.ndarray, semitones: float, formant: float) -> np.ndarray:
        self._in[: -self.hop] = self._in[self.hop :]
        self._in[-self.hop :] = hop_samples
        spectrum = np.fft.rfft(self._in * self.window)
        tuned = self._retune(spectrum, semitones, formant)
        wave = np.fft.irfft(tuned, n=self.fft_size) * self.window
        self._ola += wave
        output = self._ola[: self.hop] / self._scale
        self._ola[: -self.hop] = self._ola[self.hop :]
        self._ola[-self.hop :] = 0.0
        return output

    def _retune(self, spectrum: np.ndarray, semitones: float, formant: float) -> np.ndarray:
        half = spectrum.shape[0]
        magnitude = np.abs(spectrum)
        phase = np.angle(spectrum)
        delta = phase - self._last_phase
        self._last_phase = phase
        bins = np.arange(half, dtype=np.float64)
        expected = 2.0 * np.pi * self.hop / self.fft_size
        delta = delta - bins * expected
        delta -= 2.0 * np.pi * np.round(delta / (2.0 * np.pi))

        freq_per_bin = self.sample_rate / self.fft_size
        overlap = self.fft_size / self.hop
        true_freq = bins * freq_per_bin + delta * overlap * freq_per_bin / (2.0 * np.pi)

        envelope = _spectral_envelope(magnitude, self.sample_rate, self.fft_size, self._envelope_width_hz)
        residual = magnitude / envelope
        pitch = float(2.0 ** (semitones / 12.0))
        formant = float(formant if formant > 0 else 1.0)

        raw_index = bins * pitch
        valid = raw_index <= (half - 1)
        dest = raw_index[valid].astype(np.int32)
        syn_magn = np.zeros(half, dtype=np.float64)
        syn_freq = np.zeros(half, dtype=np.float64)
        np.add.at(syn_magn, dest, residual[valid])
        counts = np.bincount(dest, minlength=half).astype(np.float64)
        occupied = counts > 0
        syn_magn[occupied] /= counts[occupied]
        syn_freq[dest] = (true_freq * pitch)[valid]
        syn_magn *= _warp_envelope(envelope, formant)

        deviation = (syn_freq - bins * freq_per_bin) / freq_per_bin
        self._synth_phase += (2.0 * np.pi * deviation / overlap) + bins * expected
        self._synth_phase = np.angle(np.exp(1j * self._synth_phase))
        return syn_magn * np.exp(1j * self._synth_phase)

    def stretch(self, samples: np.ndarray, output_length: int, semitones: float, formant: float) -> np.ndarray:
        incoming = np.asarray(samples, dtype=np.float64).reshape(-1)
        if output_length <= 0:
            return np.zeros(0, dtype=np.float64)
        if incoming.size == output_length:
            return self.process(incoming, semitones, formant)
        # Resample moves pitch by the same ratio. Shift it back so the speed stays off the pitch knob.
        speed = incoming.size / float(output_length)
        positions = np.linspace(0.0, max(incoming.size - 1, 0), output_length)
        source = np.arange(max(incoming.size, 1), dtype=np.float64)
        resampled = np.interp(positions, source, incoming if incoming.size else np.zeros(1))
        compensation = -12.0 * float(np.log2(speed)) if speed > 0 else 0.0
        pitched = self.process(resampled, semitones + compensation, formant)
        return _match_length(pitched, output_length)


class NoiseGate:
    def __init__(self, sample_rate: int):
        self.sample_rate = sample_rate
        self.env = 0.0
        self.gain = 1.0
        self.open = True

    def reset(self) -> None:
        self.env = 0.0
        self.gain = 1.0
        self.open = True

    def process(self, samples: np.ndarray, threshold_db: float) -> np.ndarray:
        threshold = 10.0 ** (threshold_db / 20.0)
        close_at = threshold * 10.0 ** (-6.0 / 20.0)
        attack_env = _coef(self.sample_rate, 5.0)
        release_env = _coef(self.sample_rate, 80.0)
        attack_gain = _coef(self.sample_rate, 4.0)
        release_gain = _coef(self.sample_rate, 90.0)
        output = np.empty_like(samples)
        env = self.env
        gain = self.gain
        opened = self.open
        for index, sample in enumerate(samples):
            level = abs(float(sample))
            coeff = attack_env if level > env else release_env
            env = coeff * env + (1.0 - coeff) * level
            if env >= threshold:
                opened = True
            elif env < close_at:
                opened = False
            target = 1.0 if opened else 0.0
            gain_coeff = attack_gain if target > gain else release_gain
            gain = gain_coeff * gain + (1.0 - gain_coeff) * target
            output[index] = sample * gain
        self.env = env
        self.gain = gain
        self.open = opened
        return output


class PeakingEQ:
    """One presence band around 3.2 kHz. 0 dB is a true bypass of the samples."""

    def __init__(self, sample_rate: int, frequency: float = 3200.0):
        self.sample_rate = sample_rate
        self.frequency = frequency
        self._z1 = 0.0
        self._z2 = 0.0

    def reset(self) -> None:
        self._z1 = 0.0
        self._z2 = 0.0

    def process(self, samples: np.ndarray, gain_db: float) -> np.ndarray:
        if abs(gain_db) < 0.05:
            return samples
        b0, b1, b2, a1, a2 = _peaking_coeffs(self.sample_rate, self.frequency, gain_db)
        output = np.empty_like(samples)
        z1, z2 = self._z1, self._z2
        for index, sample in enumerate(samples):
            value = float(sample)
            filtered = b0 * value + z1
            z1 = b1 * value - a1 * filtered + z2
            z2 = b2 * value - a2 * filtered
            output[index] = filtered
        self._z1, self._z2 = z1, z2
        return output


class SmallRoom:
    def __init__(self, sample_rate: int, delay_ms: float = 28.0):
        self.buffer = np.zeros(max(1, int(sample_rate * delay_ms / 1000.0)), dtype=np.float64)
        self.index = 0

    def reset(self) -> None:
        self.buffer.fill(0.0)
        self.index = 0

    def process(self, samples: np.ndarray, amount: float) -> np.ndarray:
        amount = float(amount)
        output = np.empty_like(samples)
        buffer = self.buffer
        index = self.index
        length = buffer.shape[0]
        for i, sample in enumerate(samples):
            delayed = float(buffer[index])
            buffer[index] = float(sample) + delayed * 0.42
            index += 1
            if index >= length:
                index = 0
            output[i] = float(sample) * (1.0 - amount) + delayed * amount
        self.index = index
        return output


class DelayLine:
    def __init__(self, samples: int):
        self.length = max(0, int(samples))
        self.buffer = np.zeros(self.length, dtype=np.float64)

    def reset(self) -> None:
        self.buffer.fill(0.0)

    def process(self, samples: np.ndarray) -> np.ndarray:
        if self.length == 0:
            return samples
        joined = np.concatenate((self.buffer, samples))
        self.buffer = joined[-self.length :].copy()
        return joined[: samples.shape[0]]


class RateQueue:
    """Feed a time stretch from a live mic without letting the delay grow forever."""

    def __init__(self, sample_rate: int):
        self.sample_rate = sample_rate
        self.cap = int(sample_rate * SPEED_DELAY_CAP_SECONDS)
        self.pending = np.zeros(0, dtype=np.float64)
        self.actual = 1.0

    def reset(self) -> None:
        self.pending = np.zeros(0, dtype=np.float64)
        self.actual = 1.0

    def take(self, block: np.ndarray, speed: float) -> np.ndarray:
        speed = float(np.clip(speed, SPEED_MIN, SPEED_MAX))
        out_len = int(block.shape[0])
        if out_len == 0:
            self.actual = 1.0
            return block
        if abs(speed - 1.0) < 0.005:
            self.pending = np.zeros(0, dtype=np.float64)
            self.actual = 1.0
            return block
        self.pending = np.concatenate((self.pending, np.asarray(block, dtype=np.float64).reshape(-1)))
        requested = max(1, int(round(out_len * speed)))
        if self.pending.size - out_len > self.cap:
            overflow = self.pending.size - out_len - self.cap
            self.pending = self.pending[overflow:]
            requested = out_len
        requested = min(requested, int(self.pending.size))
        chunk = self.pending[:requested].copy()
        self.pending = self.pending[requested:]
        self.actual = requested / float(out_len)
        return chunk


class VoiceProcessor:
    def __init__(self, sample_rate: int = SAMPLE_RATE):
        self.sample_rate = sample_rate
        self.vocoder, self.backend = _open_vocoder(sample_rate)
        self.gate = NoiseGate(sample_rate)
        self.eq = PeakingEQ(sample_rate)
        self.room = SmallRoom(sample_rate)
        self._rate = RateQueue(sample_rate)
        self.delay_samples = self._measure_delay()
        self.dry_delay = DelayLine(self.delay_samples)
        self._pitch = 0.0
        self._formant = 1.0
        self._presence = 0.0
        self._mix = 1.0
        self._room = 0.0
        self._edge = 0.0
        self._speed = 1.0

    @property
    def actual_speed(self) -> float:
        return self._rate.actual

    @property
    def speed_delay_samples(self) -> int:
        return int(self._rate.pending.shape[0])

    def reset(self) -> None:
        self.vocoder.reset()
        self.gate.reset()
        self.eq.reset()
        self.room.reset()
        self.dry_delay.reset()
        self._pitch = 0.0
        self._formant = 1.0
        self._presence = 0.0
        self._mix = 1.0
        self._room = 0.0
        self._edge = 0.0
        self._speed = 1.0
        self._rate.reset()

    def process(self, samples: np.ndarray, timbre: Timbre) -> np.ndarray:
        block = np.asarray(samples, dtype=np.float64).reshape(-1)
        self._pitch = _approach(self._pitch, timbre.pitch_semitones, 0.45)
        self._formant = _approach(self._formant, timbre.formant, 0.45)
        self._presence = _approach(self._presence, timbre.presence_db, 0.45)
        self._mix = _approach(self._mix, timbre.mix, 0.45)
        self._room = _approach(self._room, timbre.room, 0.45)
        self._edge = _approach(self._edge, timbre.edge, 0.45)
        self._speed = _approach(self._speed, timbre.speed, 0.45)

        gated = self.gate.process(block, timbre.gate_db)
        chunk = self._rate.take(gated, self._speed)
        wet = self.vocoder.stretch(chunk, block.shape[0], self._pitch, self._formant)
        wet = _match_length(wet, block.shape[0])
        wet = self.eq.process(wet, self._presence)
        wet = _cartoon_edge(wet, self._edge)
        wet = self.room.process(wet, self._room)
        dry = self.dry_delay.process(gated)
        mixed = dry * (1.0 - self._mix) + wet * self._mix
        peak = float(np.max(np.abs(mixed))) if mixed.size else 0.0
        if peak > 0.98:
            mixed = mixed / peak * 0.98
        return mixed.astype(np.float32)

    def _measure_delay(self) -> int:
        impulse = np.zeros(self.vocoder.fft_size * 2, dtype=np.float64)
        impulse[0] = 1.0
        rendered = self.vocoder.process(impulse, 0.0, 1.0)
        self.vocoder.reset()
        if rendered.size == 0:
            return 0
        return int(np.argmax(np.abs(rendered)))


def _open_vocoder(sample_rate: int):
    try:
        from livetimbre.rust_engine import RustStretch

        return RustStretch(sample_rate), "rust"
    except OSError:
        return PhaseVocoder(sample_rate), "python"


def _ola_scale(window: np.ndarray, hop: int) -> float:
    accumulator = np.zeros(hop, dtype=np.float64)
    overlaps = window.shape[0] // hop
    squared = window * window
    for index in range(overlaps):
        start = index * hop
        accumulator += squared[start : start + hop]
    scale = float(np.mean(accumulator))
    return scale if scale > 1e-8 else 1.0


def _spectral_envelope(magnitude: np.ndarray, sample_rate: int, fft_size: int, width_hz: float) -> np.ndarray:
    bin_hz = sample_rate / float(fft_size)
    radius = max(1, int(round(width_hz / bin_hz / 2.0)))
    kernel = np.ones(radius * 2 + 1, dtype=np.float64)
    kernel /= kernel.sum()
    padded = np.pad(magnitude, radius, mode="edge")
    smooth = np.convolve(padded, kernel, mode="valid")
    return np.maximum(smooth, 1e-8)


def _warp_envelope(envelope: np.ndarray, factor: float) -> np.ndarray:
    if abs(factor - 1.0) < 1e-4:
        return envelope
    positions = np.arange(envelope.shape[0], dtype=np.float64) / factor
    return np.interp(positions, np.arange(envelope.shape[0], dtype=np.float64), envelope)


def _peaking_coeffs(sample_rate: int, frequency: float, gain_db: float, q: float = 0.9):
    amplitude = 10.0 ** (gain_db / 40.0)
    omega = 2.0 * np.pi * frequency / sample_rate
    alpha = np.sin(omega) / (2.0 * q)
    cosine = np.cos(omega)
    b0 = 1.0 + alpha * amplitude
    b1 = -2.0 * cosine
    b2 = 1.0 - alpha * amplitude
    a0 = 1.0 + alpha / amplitude
    a1 = -2.0 * cosine
    a2 = 1.0 - alpha / amplitude
    return b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0


def _coef(sample_rate: int, time_ms: float) -> float:
    return float(np.exp(-1.0 / (sample_rate * time_ms / 1000.0)))


def _cartoon_edge(samples: np.ndarray, amount: float) -> np.ndarray:
    """Even harmonics. Low values brighten a cute voice; higher values turn cartoon."""
    if amount < 0.02 or samples.size == 0:
        return samples
    shaped = np.tanh(samples * (1.0 + amount * 5.0))
    even = np.abs(shaped)
    even -= np.mean(even)
    mix = amount * 0.55
    return samples * (1.0 - mix) + even * mix


def _approach(current: float, target: float, amount: float) -> float:
    return current + (target - current) * amount


def _match_length(samples: np.ndarray, length: int) -> np.ndarray:
    if samples.shape[0] == length:
        return samples
    if samples.shape[0] > length:
        return samples[:length]
    return np.pad(samples, (0, length - samples.shape[0]))
