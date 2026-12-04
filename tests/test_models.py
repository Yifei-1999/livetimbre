import json
import tempfile
import unittest
from pathlib import Path

from livetimbre.models import ModelLibrary


class ModelLibraryTests(unittest.TestCase):
    def test_records_a_pytorch_model_without_copying_weights(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            weights = root / "少女.pth"
            weights.write_bytes(b"not-really-weights")
            library = ModelLibrary(root / "library")
            saved = library.add(str(weights))
            self.assertEqual(saved["name"], "少女")
            self.assertEqual(saved["kind"], "rvc-pth")
            self.assertTrue(saved["exists"])
            listed = library.list_models()
            self.assertEqual(listed[0]["path"], str(weights.resolve()))
            readiness = library.readiness("少女")
            self.assertFalse(readiness["ready"])
            self.assertIn("ONNX", readiness["detail"])

    def test_rejects_a_missing_or_unknown_file(self):
        with tempfile.TemporaryDirectory() as temp:
            library = ModelLibrary(Path(temp) / "library")
            with self.assertRaises(ValueError):
                library.add(str(Path(temp) / "gone.pth"))
            index = Path(temp) / "voice.index"
            index.write_text("index", encoding="utf-8")
            with self.assertRaises(ValueError):
                library.add(str(index))

    def test_same_stem_gets_another_name(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            first = root / "a" / "角色.pth"
            second = root / "b" / "角色.pth"
            first.parent.mkdir()
            second.parent.mkdir()
            first.write_bytes(b"a")
            second.write_bytes(b"b")
            library = ModelLibrary(root / "library")
            library.add(str(first))
            saved = library.add(str(second))
            self.assertEqual(saved["name"], "角色-2")
            self.assertEqual(len(library.list_models()), 2)

    def test_missing_weight_file_is_reported(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            library = ModelLibrary(root / "library")
            library.root.mkdir()
            record = {"name": "移走了", "kind": "rvc-onnx", "path": str(root / "gone.onnx")}
            (library.root / "移走了.json").write_text(json.dumps(record), encoding="utf-8")
            readiness = library.readiness("移走了")
            self.assertFalse(readiness["exists"])
            self.assertIn("不在原来的位置", readiness["detail"])
