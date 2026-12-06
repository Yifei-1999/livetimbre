import unittest

import numpy as np

from livetimbre.files import process_recording, read_wav, write_wav
from livetimbre.presets import Timbre
from livetimbre.processor import SAMPLE_RATE


def _sine(frequency: float, seconds: float = 0.8, rate: int = SAMPLE_RATE) -> np.ndarray:
    times = np.arange(int(rate * seconds)) / rate
    return (0.35 * np.sin(2.0 * np.pi * frequency * times)).astype(np.float64)


def _stack(fundamental: float, seconds: float = 0.8) -> np.ndarray:
    times = np.arange(int(SAMPLE_RATE * seconds)) / SAMPLE_RATE
    mixed = np.zeros_like(times)
    for harmonic in range(1, 5):
        mixed += (1.0 / harmonic) * np.sin(2.0 * np.pi * fundamental * harmonic * times)
    peak = float(np.max(np.abs(mixed)))
    return mixed / peak * 0.35 if peak else mixed


def _dominant(samples: np.ndarray, rate: int = SAMPLE_RATE) -> float:
    window = np.hanning(samples.shape[0])
    spectrum = np.abs(np.fft.rfft(samples * window))
    spectrum[:8] = 0.0
    return float(np.fft.rfftfreq(samples.shape[0], 1.0 / rate)[int(np.argmax(spectrum))])


class FileTests(unittest.TestCase):
    def test_octave_up_on_a_wav(self):
        source = write_wav(_stack(180.0))
        rendered = process_recording(source, Timbre(name="高", pitch_semitones=12, gate_db=-80))
        audio, rate = read_wav(rendered)
        self.assertEqual(rate, SAMPLE_RATE)
        measured = _dominant(audio[SAMPLE_RATE // 5 :])
        self.assertAlmostEqual(measured, 360.0, delta=12.0, msg=f"measured {measured:.1f} Hz")

    def test_slower_file_gets_longer(self):
        source = write_wav(_sine(200.0, seconds=0.6))
        original, _rate = read_wav(source)
        rendered = process_recording(source, Timbre(name="慢", speed=0.8, gate_db=-80))
        audio, _rate = read_wav(rendered)
        self.assertGreater(audio.shape[0], int(original.shape[0] * 1.15))
        self.assertLess(audio.shape[0], int(original.shape[0] * 1.45))

    def test_stereo_and_other_rates_become_mono_48k(self):
        tone = _sine(220.0, seconds=0.3, rate=44100)
        stereo = np.column_stack((tone, tone * 0.5)).reshape(-1)
        raw = _pcm16_wav(stereo, 44100, 2)
        audio, rate = read_wav(process_recording(raw, Timbre(name="原声", gate_db=-80)))
        self.assertEqual(rate, SAMPLE_RATE)
        self.assertGreater(audio.shape[0], int(0.25 * SAMPLE_RATE))

    def test_rejects_a_non_wav(self):
        with self.assertRaises(ValueError):
            process_recording(b"not a wav", Timbre(name="原声"))


def _pcm16_wav(samples: np.ndarray, rate: int, channels: int) -> bytes:
    pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
    header = bytearray(44)
    header[0:4] = b"RIFF"
    header[8:12] = b"WAVE"
    header[12:16] = b"fmt "
    header[16:20] = (16).to_bytes(4, "little")
    header[20:22] = (1).to_bytes(2, "little")
    header[22:24] = channels.to_bytes(2, "little")
    header[24:28] = rate.to_bytes(4, "little")
    header[28:32] = (rate * channels * 2).to_bytes(4, "little")
    header[32:34] = (channels * 2).to_bytes(2, "little")
    header[34:36] = (16).to_bytes(2, "little")
    header[36:40] = b"data"
    header[40:44] = len(pcm).to_bytes(4, "little")
    size = 36 + len(pcm)
    header[4:8] = size.to_bytes(4, "little")
    return bytes(header) + pcm


if __name__ == "__main__":
    unittest.main()
