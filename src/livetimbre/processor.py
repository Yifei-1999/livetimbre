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
SPEECH_FFT = 4096
SPEECH_HOP = 1024
SPEED_MIN = 0.8
SPEED_MAX = 1.25
PROFILE_LIVE = "live"
PROFILE_SPEECH = "speech"
# Speech mode keeps a little noise suppression even when the knob is at zero.
SPEECH_DENOISE = 0.35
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


class Biquad:
    def __init__(self):
        self._b0 = 1.0
        self._b1 = 0.0
        self._b2 = 0.0
        self._a1 = 0.0
        self._a2 = 0.0
        self._z1 = 0.0
        self._z2 = 0.0
        self._key: tuple | None = None

    def reset(self) -> None:
        self._z1 = 0.0
        self._z2 = 0.0

    def set_coeffs(self, key: tuple, b0: float, b1: float, b2: float, a1: float, a2: float) -> None:
        if key == self._key:
            return
        self._key = key
        self._b0, self._b1, self._b2 = b0, b1, b2
        self._a1, self._a2 = a1, a2

    def process(self, samples: np.ndarray) -> np.ndarray:
        if (
            abs(self._b0 - 1.0) < 1e-8
            and abs(self._b1) < 1e-8
            and abs(self._b2) < 1e-8
            and abs(self._a1) < 1e-8
            and abs(self._a2) < 1e-8
        ):
            return samples
        output = np.empty_like(samples)
        b0, b1, b2 = self._b0, self._b1, self._b2
        a1, a2 = self._a1, self._a2
        z1, z2 = self._z1, self._z2
        for index, sample in enumerate(samples):
            value = float(sample)
            filtered = b0 * value + z1
            z1 = b1 * value - a1 * filtered + z2
            z2 = b2 * value - a2 * filtered
            output[index] = filtered
        self._z1, self._z2 = z1, z2
        return output


class ToneEQ:
    """Low shelf, 3.2 kHz presence, and high shelf. 0 dB on a band leaves that band alone."""

    def __init__(self, sample_rate: int):
        self.sample_rate = sample_rate
        self.low = Biquad()
        self.mid = Biquad()
        self.high = Biquad()

    def reset(self) -> None:
        self.low.reset()
        self.mid.reset()
        self.high.reset()

    def process(self, samples: np.ndarray, low_db: float, presence_db: float, high_db: float) -> np.ndarray:
        self.low.set_coeffs((round(low_db, 2), "low"), *_shelf_coeffs(self.sample_rate, 160.0, low_db, low=True))
        self.mid.set_coeffs((round(presence_db, 2), "mid"), *_peaking_coeffs(self.sample_rate, 3200.0, presence_db))
        self.high.set_coeffs((round(high_db, 2), "high"), *_shelf_coeffs(self.sample_rate, 8000.0, high_db, low=False))
        return self.high.process(self.mid.process(self.low.process(samples)))


class _Loop:
    def __init__(self, length: int):
        self.buffer = np.zeros(max(1, int(length)), dtype=np.float64)
        self.index = 0

    def reset(self) -> None:
        self.buffer.fill(0.0)
        self.index = 0

    def mix(self, incoming: np.ndarray, feedback: float, allpass: bool) -> np.ndarray:
        count = int(incoming.shape[0])
        output = np.empty(count, dtype=np.float64)
        buffer = self.buffer
        length = int(buffer.shape[0])
        index = self.index
        cursor = 0
        while cursor < count:
            take = min(length - index, count - cursor)
            delayed = buffer[index : index + take].copy()
            piece = incoming[cursor : cursor + take]
            buffer[index : index + take] = piece + delayed * feedback
            if allpass:
                output[cursor : cursor + take] = delayed - piece * feedback
            else:
                output[cursor : cursor + take] = delayed
            index += take
            if index >= length:
                index = 0
            cursor += take
        self.index = index
        return output


class SmallReverb:
    """Eight combs and four allpasses, the Freeverb layout, scaled to this sample rate."""

    def __init__(self, sample_rate: int):
        scale = sample_rate / 44100.0
        combs = (1116, 1188, 1277, 1356, 1422, 1491, 1557, 1617)
        allpasses = (556, 441, 341, 225)
        self.combs = [_Loop(max(8, int(round(length * scale)))) for length in combs]
        self.allpasses = [_Loop(max(8, int(round(length * scale)))) for length in allpasses]
        self._damp = 0.0

    def reset(self) -> None:
        for line in self.combs:
            line.reset()
        for line in self.allpasses:
            line.reset()
        self._damp = 0.0

    def process(self, samples: np.ndarray, amount: float) -> np.ndarray:
        amount = float(amount)
        if amount < 0.005 or samples.size == 0:
            return samples
        exciting = np.asarray(samples, dtype=np.float64) * 0.12
        wet = np.zeros_like(exciting)
        for comb in self.combs:
            wet += comb.mix(exciting, 0.82, allpass=False)
        wet, self._damp = _one_pole(wet, self._damp, 0.35)
        for allpass in self.allpasses:
            wet = allpass.mix(wet, 0.5, allpass=True)
        return samples * (1.0 - amount) + wet * amount


class Compressor:
    """One envelope. Amount 0 is bypass; 1 is a speech compressor with a little makeup gain."""

    def __init__(self, sample_rate: int):
        self.sample_rate = sample_rate
        self.env = 0.0
        self.gain = 1.0

    def reset(self) -> None:
        self.env = 0.0
        self.gain = 1.0

    def process(self, samples: np.ndarray, amount: float) -> np.ndarray:
        amount = float(amount)
        if amount < 0.02 or samples.size == 0:
            return samples
        threshold_db = -24.0 + amount * 8.0
        ratio = 1.0 + amount * 4.0
        makeup = 10.0 ** (amount * 6.0 / 20.0)
        attack = _coef(self.sample_rate, 6.0)
        release = _coef(self.sample_rate, 120.0)
        output = np.empty_like(samples)
        env = self.env
        gain = self.gain
        for index, sample in enumerate(samples):
            level = abs(float(sample))
            coeff = attack if level > env else release
            env = coeff * env + (1.0 - coeff) * level
            level_db = 20.0 * np.log10(env) if env > 1e-8 else -80.0
            over = max(0.0, level_db - threshold_db)
            target = (10.0 ** ((-over * (1.0 - 1.0 / ratio)) / 20.0)) * makeup
            gain_coeff = attack if target < gain else release
            gain = gain_coeff * gain + (1.0 - gain_coeff) * target
            output[index] = float(sample) * gain
        self.env = env
        self.gain = gain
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


class SpeechDenoiser:
    """RNNoise in front of the pitch shifter. Amount 0 leaves the samples untouched."""

    def __init__(self, sample_rate: int):
        self.sample_rate = sample_rate
        self._inner = None
        self._ahead = np.zeros(0, dtype=np.float64)
        self._stash = np.zeros(0, dtype=np.float64)
        self._previous = None
        self._active = False
        if sample_rate == SAMPLE_RATE:
            try:
                from livetimbre.rust_engine import RustDenoiser

                self._inner = RustDenoiser()
            except OSError:
                self._inner = None

    @property
    def available(self) -> bool:
        return self._inner is not None

    def reset(self) -> None:
        if self._inner is not None:
            self._inner.reset()
        self._ahead = np.zeros(0, dtype=np.float64)
        self._stash = np.zeros(0, dtype=np.float64)
        self._previous = None
        self._active = False

    def process(self, samples: np.ndarray, amount: float) -> np.ndarray:
        incoming = np.asarray(samples, dtype=np.float64).reshape(-1)
        amount = float(amount)
        if self._inner is None or amount < 0.02:
            if self._active:
                self.reset()
            return incoming
        if not self._active:
            # Two frames of silence cover RNNoise's one-frame delay and a 512-sample block.
            self._ahead = np.zeros(self._inner.frame_size * 2, dtype=np.float64)
            self._active = True
        self._stash = np.concatenate((self._stash, incoming))
        frame = self._inner.frame_size
        while self._stash.size >= frame:
            current = self._stash[:frame].copy()
            self._stash = self._stash[frame:]
            cleaned = self._inner.process(current.astype(np.float32))
            dry = current if self._previous is None else self._previous
            self._previous = current
            mixed = dry * (1.0 - amount) + cleaned * amount
            self._ahead = np.concatenate((self._ahead, mixed))
        if self._ahead.size < incoming.size:
            raise RuntimeError("降噪缓冲不够")
        output = self._ahead[: incoming.size].copy()
        self._ahead = self._ahead[incoming.size :]
        return output


class VoiceProcessor:
    def __init__(self, sample_rate: int = SAMPLE_RATE):
        self.sample_rate = sample_rate
        self.vocoder, self.backend = _open_vocoder(sample_rate)
        self.profile = PROFILE_LIVE
        self.gate = NoiseGate(sample_rate)
        self.denoiser = SpeechDenoiser(sample_rate)
        self.eq = ToneEQ(sample_rate)
        self.machine = MachineTone(sample_rate)
        self.room = SmallReverb(sample_rate)
        self.compressor = Compressor(sample_rate)
        self._rate = RateQueue(sample_rate)
        self.delay_samples = self._measure_delay()
        self.dry_delay = DelayLine(self.delay_samples)
        self._pitch = 0.0
        self._formant = 1.0
        self._low = 0.0
        self._presence = 0.0
        self._high = 0.0
        self._mix = 1.0
        self._room = 0.0
        self._edge = 0.0
        self._machine = 0.0
        self._speed = 1.0
        self._compress = 0.0
        self._denoise = 0.0

    @property
    def actual_speed(self) -> float:
        return self._rate.actual

    @property
    def speed_delay_samples(self) -> int:
        return int(self._rate.pending.shape[0])

    def set_profile(self, profile: str) -> str:
        profile = PROFILE_SPEECH if profile == PROFILE_SPEECH else PROFILE_LIVE
        if profile == self.profile:
            return self.profile
        self.profile = profile
        setter = getattr(self.vocoder, "set_profile", None)
        if setter is not None:
            setter(profile)
        else:
            fft, hop = (SPEECH_FFT, SPEECH_HOP) if profile == PROFILE_SPEECH else (FFT_SIZE, HOP)
            self.vocoder = PhaseVocoder(self.sample_rate, fft, hop)
        if profile == PROFILE_SPEECH:
            self._edge = 0.0
        self.delay_samples = self._measure_delay()
        self.dry_delay = DelayLine(self.delay_samples)
        return self.profile

    def reset(self) -> None:
        self.vocoder.reset()
        self.gate.reset()
        self.denoiser.reset()
        self.eq.reset()
        self.machine.reset()
        self.room.reset()
        self.compressor.reset()
        self.dry_delay.reset()
        self._pitch = 0.0
        self._formant = 1.0
        self._low = 0.0
        self._presence = 0.0
        self._high = 0.0
        self._mix = 1.0
        self._room = 0.0
        self._edge = 0.0
        self._machine = 0.0
        self._speed = 1.0
        self._compress = 0.0
        self._denoise = 0.0
        self._rate.reset()

    def render(self, samples: np.ndarray, timbre: Timbre) -> np.ndarray:
        """Process a whole recording. Speed changes the file length instead of the live 200 ms budget."""
        audio = np.asarray(samples, dtype=np.float64).reshape(-1)
        if audio.size == 0:
            return np.zeros(0, dtype=np.float32)
        self.reset()
        self._snap(timbre)
        speed = self._speed
        audio = np.concatenate((audio, np.zeros(max(self.delay_samples, BLOCK_SIZE), dtype=np.float64)))
        parts: list[np.ndarray] = []
        cursor = 0
        while cursor < audio.shape[0]:
            remain = int(audio.shape[0] - cursor)
            if abs(speed - 1.0) < 0.005:
                piece = audio[cursor : cursor + BLOCK_SIZE]
                cursor += int(piece.shape[0])
                if piece.shape[0] < BLOCK_SIZE:
                    piece = np.pad(piece, (0, BLOCK_SIZE - piece.shape[0]))
                parts.append(self.process(piece, timbre))
                continue
            full_need = max(1, int(round(BLOCK_SIZE * speed)))
            if remain >= full_need:
                need = full_need
                out_len = BLOCK_SIZE
            else:
                need = remain
                out_len = max(1, int(round(need / speed)))
            piece = audio[cursor : cursor + need]
            cursor += need
            parts.append(self.process(piece, timbre, output_length=out_len))
        return np.concatenate(parts).astype(np.float32)

    def _snap(self, timbre: Timbre) -> None:
        edge_target = 0.0 if self.profile == PROFILE_SPEECH else timbre.edge
        denoise_target = timbre.denoise
        if self.profile == PROFILE_SPEECH:
            denoise_target = max(denoise_target, SPEECH_DENOISE)
        self._pitch = float(timbre.pitch_semitones)
        self._formant = float(timbre.formant)
        self._low = float(timbre.low_db)
        self._presence = float(timbre.presence_db)
        self._high = float(timbre.high_db)
        self._mix = float(timbre.mix)
        self._room = float(timbre.room)
        self._edge = float(edge_target)
        self._machine = float(timbre.machine)
        self._speed = float(np.clip(timbre.speed, SPEED_MIN, SPEED_MAX))
        self._compress = float(timbre.compress)
        self._denoise = float(denoise_target)

    def process(self, samples: np.ndarray, timbre: Timbre, output_length: int | None = None) -> np.ndarray:
        block = np.asarray(samples, dtype=np.float64).reshape(-1)
        self._pitch = _approach(self._pitch, timbre.pitch_semitones, 0.45)
        self._formant = _approach(self._formant, timbre.formant, 0.45)
        self._low = _approach(self._low, timbre.low_db, 0.45)
        self._presence = _approach(self._presence, timbre.presence_db, 0.45)
        self._high = _approach(self._high, timbre.high_db, 0.45)
        self._mix = _approach(self._mix, timbre.mix, 0.45)
        self._room = _approach(self._room, timbre.room, 0.45)
        edge_target = 0.0 if self.profile == PROFILE_SPEECH else timbre.edge
        denoise_target = timbre.denoise
        if self.profile == PROFILE_SPEECH:
            denoise_target = max(denoise_target, SPEECH_DENOISE)
        self._edge = _approach(self._edge, edge_target, 0.45)
        self._machine = _approach(self._machine, timbre.machine, 0.45)
        self._speed = _approach(self._speed, timbre.speed, 0.45)
        self._compress = _approach(self._compress, timbre.compress, 0.45)
        self._denoise = _approach(self._denoise, denoise_target, 0.45)

        gated = self.gate.process(block, timbre.gate_db)
        cleaned = self.denoiser.process(gated, self._denoise)
        out_len = int(block.shape[0] if output_length is None else output_length)
        if output_length is None:
            chunk = self._rate.take(cleaned, self._speed)
        else:
            chunk = cleaned
        wet = self.vocoder.stretch(chunk, out_len, self._pitch, self._formant)
        wet = _match_length(wet, out_len)
        wet = self.eq.process(wet, self._low, self._presence, self._high)
        wet = _cartoon_edge(wet, self._edge)
        wet = self.machine.process(wet, self._machine)
        wet = self.room.process(wet, self._room)
        dry_in = cleaned if cleaned.shape[0] == out_len else _resample_linear(cleaned, out_len)
        dry = self.dry_delay.process(dry_in)
        mixed = dry * (1.0 - self._mix) + wet * self._mix
        mixed = self.compressor.process(mixed, self._compress)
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


def _one_pole(samples: np.ndarray, state: float, coeff: float) -> tuple[np.ndarray, float]:
    output = np.empty_like(samples)
    mix = 1.0 - coeff
    value = state
    for index, sample in enumerate(samples):
        value = mix * float(sample) + coeff * value
        output[index] = value
    return output, value


def _shelf_coeffs(sample_rate: int, frequency: float, gain_db: float, low: bool):
    if abs(gain_db) < 0.05:
        return 1.0, 0.0, 0.0, 0.0, 0.0
    amplitude = 10.0 ** (gain_db / 40.0)
    omega = 2.0 * np.pi * frequency / sample_rate
    sine = np.sin(omega)
    cosine = np.cos(omega)
    alpha = sine / 2.0 * np.sqrt(2.0)
    rooted = 2.0 * np.sqrt(amplitude) * alpha
    sign = -1.0 if low else 1.0
    b0 = amplitude * ((amplitude + 1.0) + sign * (amplitude - 1.0) * cosine + rooted)
    b1 = sign * -2.0 * amplitude * ((amplitude - 1.0) + sign * (amplitude + 1.0) * cosine)
    b2 = amplitude * ((amplitude + 1.0) + sign * (amplitude - 1.0) * cosine - rooted)
    a0 = (amplitude + 1.0) - sign * (amplitude - 1.0) * cosine + rooted
    a1 = sign * 2.0 * ((amplitude - 1.0) - sign * (amplitude + 1.0) * cosine)
    a2 = (amplitude + 1.0) - sign * (amplitude - 1.0) * cosine - rooted
    return b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0


def _peaking_coeffs(sample_rate: int, frequency: float, gain_db: float, q: float = 0.9):
    if abs(gain_db) < 0.05:
        return 1.0, 0.0, 0.0, 0.0, 0.0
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


class MachineTone:
    """Ring modulation. Amount 0 leaves the samples untouched."""

    def __init__(self, sample_rate: int, frequency: float = 70.0):
        self.sample_rate = sample_rate
        self.frequency = frequency
        self.phase = 0.0

    def reset(self) -> None:
        self.phase = 0.0

    def process(self, samples: np.ndarray, amount: float) -> np.ndarray:
        if amount < 0.02 or samples.size == 0:
            return samples
        count = samples.shape[0]
        steps = np.arange(count, dtype=np.float64)
        carrier = np.sin(self.phase + 2.0 * np.pi * self.frequency * steps / self.sample_rate)
        self.phase = float((self.phase + 2.0 * np.pi * self.frequency * count / self.sample_rate) % (2.0 * np.pi))
        mix = float(amount) * 0.85
        return samples * (1.0 - mix) + samples * carrier * mix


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


def _resample_linear(samples: np.ndarray, length: int) -> np.ndarray:
    if samples.shape[0] == length:
        return samples
    if length <= 0:
        return np.zeros(0, dtype=np.float64)
    if samples.shape[0] == 0:
        return np.zeros(length, dtype=np.float64)
    positions = np.linspace(0.0, samples.shape[0] - 1, length)
    return np.interp(positions, np.arange(samples.shape[0], dtype=np.float64), samples)


def _match_length(samples: np.ndarray, length: int) -> np.ndarray:
    if samples.shape[0] == length:
        return samples
    if samples.shape[0] > length:
        return samples[:length]
    return np.pad(samples, (0, length - samples.shape[0]))
