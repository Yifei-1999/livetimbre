import unittest

from livetimbre.route import plan_route


def _input(device_id: int, name: str) -> dict:
    return {"id": device_id, "name": name, "inputs": 1, "outputs": 0}


def _output(device_id: int, name: str) -> dict:
    return {"id": device_id, "name": name, "inputs": 0, "outputs": 2}


class RouteTests(unittest.TestCase):
    def test_virtual_cable_becomes_the_stream_output(self):
        devices = [
            _input(0, "麦克风 (Misiom-Aries)"),
            _input(1, "CABLE Output (VB-Audio Virtual C"),
            _output(10000, "扬声器 (Misiom-Aries)"),
            _output(10001, "CABLE Input (VB-Audio Virtual C"),
        ]
        route = plan_route(devices)
        self.assertTrue(route["ready"])
        self.assertEqual(route["outputDevice"], 10001)
        self.assertEqual(route["inputDevice"], 0)
        self.assertEqual(route["monitorDevice"], 10000)
        self.assertIn("CABLE Output", route["message"])

    def test_missing_virtual_microphone_is_not_ready(self):
        devices = [
            _input(0, "麦克风"),
            _output(10000, "扬声器"),
        ]
        route = plan_route(devices)
        self.assertFalse(route["ready"])
        self.assertIsNone(route["outputDevice"])
        self.assertIn("虚拟麦克风", route["message"])

    def test_explicit_output_is_kept(self):
        devices = [
            _output(10000, "扬声器"),
            _output(10001, "CABLE Input (VB-Audio Virtual C"),
        ]
        route = plan_route(devices, {"outputDevice": 10000})
        self.assertEqual(route["outputDevice"], 10000)
        self.assertTrue(route["ready"])

    def test_stereo_mix_is_not_the_microphone(self):
        devices = [
            _input(0, "立体声混音"),
            _input(1, "Microphone (USB)"),
            _output(10000, "Speakers"),
        ]
        route = plan_route(devices)
        self.assertEqual(route["inputDevice"], 1)

    def test_monitor_stays_closed_when_ear_return_is_off(self):
        devices = [
            _input(0, "麦克风"),
            _output(10000, "扬声器"),
            _output(10001, "CABLE Input (VB-Audio Virtual C"),
        ]
        route = plan_route(devices, monitor_enabled=False)
        self.assertIsNone(route["monitorDevice"])
        self.assertEqual(route["outputDevice"], 10001)

    def test_voicemeeter_input_is_the_stream_output(self):
        devices = [
            _input(0, "VoiceMeeter Output"),
            _output(10002, "VoiceMeeter Input"),
            _output(10000, "耳机"),
        ]
        route = plan_route(devices)
        self.assertEqual(route["outputDevice"], 10002)
        self.assertEqual(route["monitorDevice"], 10000)
        self.assertEqual(route["captureName"], "VoiceMeeter Output")
