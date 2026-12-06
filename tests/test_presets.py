import json
import tempfile
import unittest
from pathlib import Path

from livetimbre.hotkeys import conflicting_name, custom_chords, normalize_hotkey
from livetimbre.presets import PresetStore, Timbre


class PresetTests(unittest.TestCase):
    def test_clamp_and_roundtrip(self):
        timbre = Timbre.from_dict(
            {
                "name": "  我的口播  ",
                "pitchSemitones": 40,
                "formantShift": 0.2,
                "gateThresholdDb": -5,
                "presenceDb": 30,
                "lowDb": 40,
                "highDb": -40,
                "compress": 3,
                "denoise": 4,
                "machine": 4,
                "mix": 3,
                "reverbMix": 0.9,
                "note": "试",
            }
        )
        self.assertEqual(timbre.name, "我的口播")
        self.assertEqual(timbre.pitch_semitones, 16.0)
        self.assertEqual(timbre.formant, 0.5)
        self.assertEqual(timbre.gate_db, -15.0)
        self.assertEqual(timbre.presence_db, 12.0)
        self.assertEqual(timbre.low_db, 12.0)
        self.assertEqual(timbre.high_db, -12.0)
        self.assertEqual(timbre.compress, 1.0)
        self.assertEqual(timbre.denoise, 1.0)
        self.assertEqual(timbre.machine, 1.0)
        self.assertEqual(timbre.mix, 1.0)
        self.assertEqual(timbre.room, 0.45)
        self.assertEqual(timbre.speed, 1.0)
        self.assertEqual(timbre.hotkey, "")
        again = Timbre.from_dict(json.loads(json.dumps(timbre.to_dict())))
        self.assertEqual(again, timbre)

    def test_user_preset_shadows_bundled_name(self):
        with tempfile.TemporaryDirectory() as temp:
            bundled = Path(temp) / "bundled"
            user = Path(temp) / "user"
            bundled.mkdir()
            (bundled / "a.json").write_text(
                json.dumps({"name": "原声", "pitchSemitones": 0, "formant": 1}),
                encoding="utf-8",
            )
            store = PresetStore(user_dir=user, bundled_dir=bundled)
            store.save_user(Timbre(name="原声", pitch_semitones=-2, formant=0.9))
            listed = store.list_presets()
            self.assertEqual(len(listed), 1)
            self.assertEqual(listed[0]["source"], "user")
            self.assertEqual(listed[0]["pitchSemitones"], -2)
            store.delete_user("原声")
            self.assertEqual(store.list_presets()[0]["source"], "bundled")

    def test_hotkey_is_saved_and_rejects_a_duplicate(self):
        stored = Timbre.from_dict({"name": "卡通", "hotkey": "Ctrl + Alt + K"})
        self.assertEqual(stored.hotkey, "ctrl+alt+k")
        self.assertEqual(normalize_hotkey("ctrl+alt+1"), "")
        self.assertEqual(normalize_hotkey("k"), "")
        presets = [
            {"name": "卡通", "hotkey": "ctrl+alt+k"},
            {"name": "大叔", "hotkey": "ctrl+shift+u"},
        ]
        self.assertEqual(conflicting_name(presets, "ctrl+alt+k", "女声"), "卡通")
        self.assertEqual(conflicting_name(presets, "ctrl+alt+k", "卡通"), "")
        chords = custom_chords(presets)
        self.assertEqual(chords[0][0], "卡通")
        self.assertEqual(chords[1][0], "大叔")
        self.assertEqual(chords[0][2], ord("K"))

    def test_bundled_robot_and_kitten(self):
        with tempfile.TemporaryDirectory() as temp:
            store = PresetStore(user_dir=Path(temp))
            robot = store.get("机器人")
            kitten = store.get("小猫")
        self.assertGreater(robot.machine, 0.5)
        self.assertEqual(kitten.machine, 0.0)
        self.assertGreater(kitten.pitch_semitones, 10.0)

    def test_rejects_nameless_preset(self):
        with self.assertRaises(ValueError):
            Timbre.from_dict({"pitchSemitones": 1})


if __name__ == "__main__":
    unittest.main()
