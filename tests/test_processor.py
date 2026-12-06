import unittest

import numpy as np

from livetimbre.presets import Timbre
from livetimbre.processor import SAMPLE_RATE, PhaseVocoder, VoiceProcessor


def _sine(frequency: float, seconds: float = 1.0, amplitude: float = 0.4) -> np.ndarray:
    times = np.arange(int(SAMPLE_RATE * seconds)) / SAMPLE_RATE
    return amplitude * np.sin(2.0 * np.pi * frequency * times)


def _dominant_frequency(samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> float:
    if samples.size < 16:
        return 0.0
    window = np.hanning(samples.shape[0])
    spectrum = np.abs(np.fft.rfft(samples * window))
    spectrum[:8] = 0.0
    return float(np.fft.rfftfreq(samples.shape[0], 1.0 / sample_rate)[int(np.argmax(spectrum))])


def _envelope_peak(samples: np.ndarray, low_hz: float = 300.0) -> float:
    spectrum = np.abs(np.fft.rfft(samples * np.hanning(samples.shape[0])))
    bin_hz = SAMPLE_RATE / samples.shape[0]
    radius = max(1, int(round(380.0 / bin_hz / 2.0)))
    kernel = np.ones(radius * 2 + 1)
    kernel /= kernel.sum()
    envelope = np.convolve(np.pad(spectrum, radius, mode="edge"), kernel, mode="valid")
    freqs = np.fft.rfftfreq(samples.shape[0], 1.0 / SAMPLE_RATE)
    region = (freqs >= low_hz) & (freqs <= 4000.0)
    index = int(np.argmax(envelope[region]))
    return float(freqs[region][index])


def _correlation(left: np.ndarray, right: np.ndarray) -> float:
    length = min(left.shape[0], right.shape[0])
    a = left[:length] - np.mean(left[:length])
    b = right[:length] - np.mean(right[:length])
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom < 1e-8:
        return 0.0
    return float(np.dot(a, b) / denom)


class ProcessorTests(unittest.TestCase):
    def test_output_length_matches_hop_multiple(self):
        vocoder = PhaseVocoder()
        block = np.zeros(4096, dtype=np.float64)
        rendered = vocoder.process(block, 0.0, 1.0)
        self.assertEqual(rendered.shape[0], block.shape[0])

    def test_pitch_up_one_octave(self):
        vocoder = PhaseVocoder()
        source = _harmonic_stack(220.0)
        rendered = vocoder.process(source, 12.0, 1.0)
        start = int(0.35 * SAMPLE_RATE)
        measured = _dominant_frequency(rendered[start:])
        self.assertAlmostEqual(measured, 440.0, delta=25.0, msg=f"measured {measured:.1f} Hz")

    def test_identity_keeps_frequency_and_level(self):
        vocoder = PhaseVocoder()
        source = _sine(180.0, seconds=1.0, amplitude=0.35)
        rendered = vocoder.process(source, 0.0, 1.0)
        start = int(0.3 * SAMPLE_RATE)
        measured = _dominant_frequency(rendered[start:])
        self.assertAlmostEqual(measured, 180.0, delta=8.0, msg=f"measured {measured:.1f} Hz")
        ratio = float(np.sqrt(np.mean(rendered[start:] ** 2)) / np.sqrt(np.mean(source[start:] ** 2)))
        self.assertGreater(ratio, 0.55)
        self.assertLess(ratio, 1.45)

    def test_formant_moves_without_moving_pitch(self):
        vocoder = PhaseVocoder()
        source = _harmonic_voice(150.0, formant_hz=900.0)
        dry = vocoder.process(source, 0.0, 1.0)
        vocoder.reset()
        shifted = vocoder.process(source, 0.0, 1.45)
        start = int(0.3 * SAMPLE_RATE)
        dry_peak = _envelope_peak(dry[start:], low_hz=550.0)
        moved_peak = _envelope_peak(shifted[start:], low_hz=550.0)
        pitch = _autocorrelation_pitch(shifted[start:])
        self.assertAlmostEqual(pitch, 150.0, delta=12.0, msg=f"pitch moved to {pitch:.1f} Hz")
        self.assertGreater(moved_peak, dry_peak * 1.2, msg=f"{dry_peak:.0f} -> {moved_peak:.0f}")
        self.assertLess(moved_peak, dry_peak * 1.75, msg=f"{dry_peak:.0f} -> {moved_peak:.0f}")

    def test_neutral_timbre_resembles_input(self):
        processor = VoiceProcessor()
        source = _sine(200.0, seconds=1.0, amplitude=0.45).astype(np.float32)
        rendered = processor.process(source, Timbre(name="原声", gate_db=-80))
        lag = processor.delay_samples
        score = _correlation(source[:-lag].astype(np.float64), rendered[lag:].astype(np.float64))
        self.assertGreater(score, 0.85, msg=f"correlation {score:.3f}, delay {lag}")

    def test_slower_speech_stays_inside_the_delay_budget(self):
        processor = VoiceProcessor()
        timbre = Timbre(name="慢", speed=0.8, gate_db=-80, mix=1)
        block = np.zeros(512, dtype=np.float32)
        for _ in range(500):
            rendered = processor.process(block, timbre)
            self.assertEqual(rendered.shape[0], 512)
        self.assertLessEqual(processor.speed_delay_samples, int(SAMPLE_RATE * 0.2) + 512)
        self.assertGreater(processor.actual_speed, 0.79)
        self.assertLess(processor.actual_speed, 1.01)

    def test_gate_drops_quiet_noise(self):
        processor = VoiceProcessor()
        noise = (0.0004 * np.random.default_rng(0).standard_normal(SAMPLE_RATE)).astype(np.float32)
        rendered = processor.process(noise, Timbre(name="门", gate_db=-50, mix=0.0))
        tail = rendered[SAMPLE_RATE // 2 :]
        self.assertLess(float(np.sqrt(np.mean(tail**2))), 0.00015)


def _autocorrelation_pitch(samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> float:
    centered = samples - np.mean(samples)
    correlation = np.correlate(centered, centered, mode="full")
    correlation = correlation[correlation.shape[0] // 2 :]
    low = int(sample_rate / 300.0)
    high = min(correlation.shape[0] - 1, int(sample_rate / 80.0))
    lag = low + int(np.argmax(correlation[low:high]))
    return float(sample_rate / lag)


def _harmonic_stack(fundamental: float, seconds: float = 1.2) -> np.ndarray:
    times = np.arange(int(SAMPLE_RATE * seconds)) / SAMPLE_RATE
    mixed = np.zeros_like(times)
    for harmonic in range(1, 16):
        mixed += (1.0 / harmonic) * np.sin(2.0 * np.pi * fundamental * harmonic * times)
    peak = np.max(np.abs(mixed))
    return mixed / peak * 0.4 if peak > 0 else mixed


def _harmonic_voice(fundamental: float, formant_hz: float) -> np.ndarray:
    times = np.arange(int(SAMPLE_RATE * 1.2)) / SAMPLE_RATE
    mixed = np.zeros_like(times)
    for harmonic in range(1, 28):
        mixed += np.sin(2.0 * np.pi * fundamental * harmonic * times)
    return _resonator(mixed, formant_hz)


def _resonator(samples: np.ndarray, frequency: float) -> np.ndarray:
    omega = 2.0 * np.pi * frequency / SAMPLE_RATE
    radius = 0.985
    a1 = -2.0 * radius * np.cos(omega)
    a2 = radius * radius
    output = np.zeros_like(samples)
    x1 = x2 = y1 = y2 = 0.0
    for index, sample in enumerate(samples):
        value = float(sample) - a1 * y1 - a2 * y2
        output[index] = value + 0.2 * x1
        x2, x1 = x1, float(sample)
        y2, y1 = y1, value
    peak = np.max(np.abs(output))
    return output / peak * 0.4 if peak > 0 else output


if __name__ == "__main__":
    unittest.main()
