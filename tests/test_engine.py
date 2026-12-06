import unittest

import numpy as np

from livetimbre.engine import AudioEngine, scale_block
from livetimbre.server import _monitor_level


class ScaleBlockTests(unittest.TestCase):
    def test_full_level_is_the_same_block(self):
        block = np.linspace(-0.5, 0.5, 16, dtype=np.float32)
        self.assertIs(scale_block(block, 1.0, 1.0), block)

    def test_zero_is_silence_and_leaves_the_stream_block(self):
        block = np.ones(8, dtype=np.float32)
        heard = scale_block(block, 0.0, 0.0)
        np.testing.assert_array_equal(heard, np.zeros(8, dtype=np.float32))
        np.testing.assert_array_equal(block, np.ones(8, dtype=np.float32))

    def test_ramp_moves_across_the_block(self):
        block = np.ones(4, dtype=np.float32)
        heard = scale_block(block, 1.0, 0.0)
        self.assertAlmostEqual(float(heard[0]), 1.0, places=5)
        self.assertAlmostEqual(float(heard[-1]), 0.0, places=5)


class MonitorLevelTests(unittest.TestCase):
    def test_level_clamps_to_the_headphone_range(self):
        engine = AudioEngine()
        self.assertEqual(engine.set_monitor_level(2.0), 1.0)
        self.assertEqual(engine.set_monitor_level(-0.2), 0.0)
        self.assertEqual(engine.monitor_level, 0.0)

    def test_saved_level_rejects_junk(self):
        self.assertEqual(_monitor_level(None), 1.0)
        self.assertEqual(_monitor_level("loud"), 1.0)
        self.assertEqual(_monitor_level(float("nan")), 1.0)
        self.assertEqual(_monitor_level(0.4), 0.4)
        self.assertEqual(_monitor_level(3), 1.0)
