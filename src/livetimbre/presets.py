"""Timbre presets stored as JSON. User files stay outside the git repo."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from livetimbre.hotkeys import normalize_hotkey


def app_dir() -> Path:
    base = os.environ.get("APPDATA")
    if base:
        return Path(base) / "livetimbre"
    return Path.home() / ".livetimbre"


@dataclass(frozen=True)
class Timbre:
    name: str
    pitch_semitones: float = 0.0
    formant: float = 1.0
    gate_db: float = -50.0
    low_db: float = 0.0
    presence_db: float = 0.0
    high_db: float = 0.0
    mix: float = 1.0
    room: float = 0.0
    edge: float = 0.0
    machine: float = 0.0
    speed: float = 1.0
    compress: float = 0.0
    denoise: float = 0.0
    hotkey: str = ""
    note: str = ""

    def clamp(self) -> Timbre:
        name = self.name.strip()[:40] or "未命名"
        return Timbre(
            name=name,
            pitch_semitones=_clamp(self.pitch_semitones, -16.0, 16.0),
            formant=_clamp(self.formant, 0.5, 2.0),
            gate_db=_clamp(self.gate_db, -80.0, -15.0),
            low_db=_clamp(self.low_db, -12.0, 12.0),
            presence_db=_clamp(self.presence_db, -12.0, 12.0),
            high_db=_clamp(self.high_db, -12.0, 12.0),
            mix=_clamp(self.mix, 0.0, 1.0),
            room=_clamp(self.room, 0.0, 0.45),
            edge=_clamp(self.edge, 0.0, 1.0),
            machine=_clamp(self.machine, 0.0, 1.0),
            speed=_clamp(self.speed, 0.8, 1.25),
            compress=_clamp(self.compress, 0.0, 1.0),
            denoise=_clamp(self.denoise, 0.0, 1.0),
            hotkey=normalize_hotkey(self.hotkey),
            note=str(self.note)[:200],
        )

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "pitchSemitones": self.pitch_semitones,
            "formant": self.formant,
            "gateThresholdDb": self.gate_db,
            "lowDb": self.low_db,
            "presenceDb": self.presence_db,
            "highDb": self.high_db,
            "mix": self.mix,
            "room": self.room,
            "edge": self.edge,
            "machine": self.machine,
            "speed": self.speed,
            "compress": self.compress,
            "denoise": self.denoise,
            "hotkey": self.hotkey,
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, data: dict) -> Timbre:
        if not isinstance(data, dict):
            raise ValueError("音色文件必须是 JSON 对象")
        name = str(data.get("name", "")).strip()
        if not name:
            raise ValueError("音色需要一个名字")
        formant = data.get("formant", data.get("formantShift", 1.0))
        return cls(
            name=name,
            pitch_semitones=float(data.get("pitchSemitones", 0.0)),
            formant=float(formant),
            gate_db=float(data.get("gateThresholdDb", -50.0)),
            low_db=float(data.get("lowDb", 0.0)),
            presence_db=float(data.get("presenceDb", 0.0)),
            high_db=float(data.get("highDb", 0.0)),
            mix=float(data.get("mix", 1.0)),
            room=float(data.get("room", data.get("reverbMix", 0.0))),
            edge=float(data.get("edge", 0.0)),
            machine=float(data.get("machine", 0.0)),
            speed=float(data.get("speed", 1.0)),
            compress=float(data.get("compress", 0.0)),
            denoise=float(data.get("denoise", 0.0)),
            hotkey=str(data.get("hotkey", "")),
            note=str(data.get("note", "")),
        ).clamp()


class PresetStore:
    def __init__(self, user_dir: Path | None = None, bundled_dir: Path | None = None):
        self.user_dir = user_dir if user_dir is not None else app_dir() / "presets"
        self.bundled_dir = bundled_dir or Path(__file__).resolve().parent / "bundled_presets"
        self.user_dir.mkdir(parents=True, exist_ok=True)

    def list_presets(self) -> list[dict]:
        bundled = self._read_dir(self.bundled_dir, "bundled")
        user = self._read_dir(self.user_dir, "user")
        by_name = {item["name"]: item for item in bundled}
        order = [item["name"] for item in bundled]
        for item in user:
            if item["name"] not in by_name:
                order.append(item["name"])
            by_name[item["name"]] = item
        return [by_name[name] for name in order]

    def get(self, name: str) -> Timbre:
        for item in self.list_presets():
            if item["name"] == name:
                return Timbre.from_dict(item)
        raise KeyError(name)

    def save_user(self, timbre: Timbre) -> Timbre:
        stored = timbre.clamp()
        path = self.user_dir / f"{_safe_filename(stored.name)}.json"
        path.write_text(
            json.dumps(stored.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return stored

    def delete_user(self, name: str) -> None:
        path = self.user_dir / f"{_safe_filename(name)}.json"
        if not path.exists():
            raise KeyError(name)
        path.unlink()

    def _read_dir(self, directory: Path, source: str) -> list[dict]:
        if not directory.exists():
            return []
        items = []
        for path in sorted(directory.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                timbre = Timbre.from_dict(data)
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                continue
            item = timbre.to_dict()
            item["source"] = source
            items.append(item)
        return items


def load_settings() -> dict:
    path = app_dir() / "settings.json"
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def save_settings(settings: dict) -> None:
    folder = app_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "settings.json"
    path.write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _clamp(value: float, low: float, high: float) -> float:
    number = float(value)
    return min(high, max(low, number))


def _safe_filename(name: str) -> str:
    cleaned = "".join(char for char in name if char not in '<>:"/\\|?*').strip().rstrip(".")
    return cleaned or "timbre"
