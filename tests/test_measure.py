import unittest

import numpy as np

from livetimbre.measure import find_delay_ms, make_probe
from livetimbre.processor import SAMPLE_RATE


class MeasureTests(unittest.TestCase):
    def test_finds_a_delayed_probe(self):
        probe = make_probe()
        delay = 1800
        recorded = np.concatenate((np.zeros(delay, dtype=np.float32), probe, np.zeros(4000, dtype=np.float32)))
        found, confidence = find_delay_ms(recorded, probe, SAMPLE_RATE)
        self.assertIsNotNone(found)
        self.assertAlmostEqual(found, delay / SAMPLE_RATE * 1000.0, delta=0.1)
        self.assertGreater(confidence, 6.0)

    def test_quiet_noise_is_not_a_measurement(self):
        probe = make_probe()
        noise = np.zeros(SAMPLE_RATE, dtype=np.float32)
        found, _confidence = find_delay_ms(noise, probe, SAMPLE_RATE)
        self.assertIsNone(found)


if __name__ == "__main__":
    unittest.main()
