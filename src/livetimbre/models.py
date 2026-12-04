"""Local voice-model library. Weights stay outside the git repository."""

from __future__ import annotations

import json
from pathlib import Path

from livetimbre.presets import app_dir


class ModelLibrary:
    def __init__(self, root: Path | None = None):
        self.root = root if root is not None else app_dir() / "models"

    def list_models(self) -> list[dict]:
        if not self.root.exists():
            return []
        found = []
        for path in sorted(self.root.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(data, dict) and data.get("name") and data.get("path"):
                found.append(_describe(data))
        return found

    def add(self, source: str) -> dict:
        path = Path(source).expanduser()
        if not path.is_file():
            raise ValueError("找不到这个模型文件")
        kind = _kind(path)
        name = _unique_name(self, path.stem)
        record = {"name": name, "kind": kind, "path": str(path.resolve())}
        self.root.mkdir(parents=True, exist_ok=True)
        destination = self.root / f"{_filename(name)}.json"
        destination.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return _describe(record)

    def get(self, name: str) -> dict:
        for model in self.list_models():
            if model["name"] == name:
                return model
        raise KeyError(name)

    def readiness(self, name: str) -> dict:
        model = self.get(name)
        ready, detail = _readiness(model["kind"], model["exists"])
        return {**model, "ready": ready, "detail": detail}


def _describe(data: dict) -> dict:
    path = Path(str(data["path"]))
    return {
        "name": str(data["name"]),
        "kind": str(data.get("kind") or _kind(path)),
        "path": str(path),
        "exists": path.is_file(),
    }


def _filename(name: str) -> str:
    cleaned = "".join(char for char in name if char not in '<>:"/\\|?*').strip().rstrip(".")
    return cleaned or "model"


def _kind(path: Path) -> str:
    suffix = path.suffix.casefold()
    if suffix == ".onnx":
        return "rvc-onnx"
    if suffix == ".pth":
        return "rvc-pth"
    raise ValueError("模型文件需要是 .onnx 或 .pth")


def _unique_name(library: ModelLibrary, stem: str) -> str:
    base = stem.strip()[:40] or "模型"
    taken = {model["name"] for model in library.list_models()}
    if base not in taken:
        return base
    for index in range(2, 100):
        candidate = f"{base[:36]}-{index}"
        if candidate not in taken:
            return candidate
    raise ValueError("同名模型太多")


def _readiness(kind: str, exists: bool) -> tuple[bool, str]:
    if not exists:
        return False, "模型文件已经不在原来的位置。"
    if kind == "rvc-pth":
        return False, "已记下这个 PyTorch 模型。实时推理使用 ONNX，转换接上之后就能加载。"
    if kind == "rvc-onnx":
        if not _onnx_runtime_available():
            return False, "已记下这个 ONNX 模型。还要安装 ONNX 推理运行时才能开口。"
        return False, "已记下这个 ONNX 模型。声码器还在接入，现在开口仍用参数音色。"
    return False, "还不认识这种模型。"


def _onnx_runtime_available() -> bool:
    try:
        import onnxruntime  # noqa: F401
    except ImportError:
        return False
    return True
