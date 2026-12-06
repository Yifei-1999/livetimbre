"""Local-only HTTP UI. Audio never leaves this machine."""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from livetimbre.engine import AudioEngine
from livetimbre.files import process_recording
from livetimbre.measure import measure_loopback
from livetimbre.hotkeys import PresetHotkeys, conflicting_name, custom_chords
from livetimbre.models import ModelLibrary
from livetimbre.presets import PresetStore, Timbre, load_settings, save_settings
from livetimbre.processor import BLOCK_SIZE, SAMPLE_RATE
from livetimbre.route import plan_route
from livetimbre.wasapi import estimated_io_ms
from livetimbre.window import open_compact

UI_PATH = Path(__file__).resolve().parent / "ui" / "index.html"
COMPACT_PATH = Path(__file__).resolve().parent / "ui" / "compact.html"


class AppServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 8731):
        self.host = host
        self.port = port
        self.engine = AudioEngine()
        self.store = PresetStore()
        self.library = ModelLibrary()
        self.settings = load_settings()
        self.voice_mode = _voice_mode(self.settings.get("voiceMode"))
        self.model_name = self.settings.get("model") if isinstance(self.settings.get("model"), str) else ""
        self.monitor_enabled = self.settings.get("monitorEnabled") is not False
        self.monitor_level = self.engine.set_monitor_level(_monitor_level(self.settings.get("monitorLevel", 1.0)))
        self.profile = _profile(self.settings.get("profile"))
        if self.profile != "live":
            self.engine.set_profile(self.profile)
        self.hotkeys = PresetHotkeys(self._select_preset_index, self._select_preset_name)
        self._restore_last_timbre()
        handler = self._handler_class()
        self.httpd = ThreadingHTTPServer((host, port), handler)

    def serve(self) -> None:
        self.refresh_hotkeys()
        self.hotkeys.start()
        try:
            self.httpd.serve_forever()
        finally:
            self.hotkeys.stop()
            self.engine.stop()
            self.httpd.server_close()

    def select_preset(self, name: str) -> dict:
        try:
            timbre = self.store.get(name)
        except KeyError as exc:
            raise ValueError("没有这个音色") from exc
        self.engine.set_timbre(timbre)
        self.settings["lastPreset"] = timbre.name
        save_settings(self.settings)
        return self.state()

    def render_wav(self, data: bytes) -> bytes:
        if self.voice_mode == "model":
            raise ValueError("模型音色还不能处理整段录音，先切回参数音色")
        return process_recording(data, self.engine.current_timbre(), self.profile)

    def set_profile(self, profile: str) -> dict:
        self.profile = _profile(profile)
        self.engine.set_profile(self.profile)
        self.settings["profile"] = self.profile
        save_settings(self.settings)
        return self.state()

    def set_monitor(self, enabled: bool | None = None, level=None) -> dict:
        if level is not None:
            self.monitor_level = self.engine.set_monitor_level(_monitor_level(level))
            self.settings["monitorLevel"] = self.monitor_level
        if enabled is not None:
            self.monitor_enabled = bool(enabled)
            self.settings["monitorEnabled"] = self.monitor_enabled
            if self.engine.running:
                if not self.monitor_enabled:
                    self.engine.set_monitor(None)
                else:
                    chosen = {
                        "inputDevice": self.engine.input_device,
                        "outputDevice": self.engine.output_device,
                        "monitorDevice": self.settings.get("monitorDevice"),
                    }
                    route = plan_route(self.engine.list_devices(), chosen, monitor_enabled=True)
                    self.engine.set_monitor(route["monitorDevice"])
                    self.settings["monitorDevice"] = self.engine.monitor_device
        if enabled is not None or level is not None:
            save_settings(self.settings)
        return self.state()

    def refresh_hotkeys(self) -> None:
        self.hotkeys.set_custom(custom_chords(self.store.list_presets()))

    def _select_preset_name(self, name: str) -> None:
        try:
            timbre = self.store.get(name)
        except KeyError:
            return
        self.engine.set_timbre(timbre)
        self.settings["lastPreset"] = timbre.name
        save_settings(self.settings)

    def _select_preset_index(self, index: int) -> None:
        presets = self.store.list_presets()
        if index < 0 or index >= len(presets):
            return
        timbre = Timbre.from_dict(presets[index])
        self.engine.set_timbre(timbre)
        self.settings["lastPreset"] = timbre.name
        save_settings(self.settings)

    def _restore_last_timbre(self) -> None:
        name = self.settings.get("lastPreset")
        if not isinstance(name, str) or not name:
            name = "原声"
        try:
            self.engine.set_timbre(self.store.get(name))
        except KeyError:
            try:
                self.engine.set_timbre(self.store.get("原声"))
            except KeyError:
                pass

    def _handler_class(self):
        app = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args) -> None:
                return

            def do_GET(self) -> None:
                try:
                    self._get()
                except Exception as exc:
                    self._json(500, {"error": str(exc)})

            def do_POST(self) -> None:
                try:
                    self._post()
                except (ValueError, TypeError, json.JSONDecodeError) as exc:
                    self._json(400, {"error": str(exc)})
                except Exception as exc:
                    self._json(500, {"error": str(exc)})

            def do_DELETE(self) -> None:
                try:
                    parsed = urlparse(self.path)
                    if parsed.path != "/api/presets":
                        self._json(404, {"error": "没有这个接口"})
                        return
                    name = parse_qs(parsed.query).get("name", [""])[0]
                    app.store.delete_user(name)
                    app.refresh_hotkeys()
                    self._json(200, {"ok": True})
                except KeyError:
                    self._json(404, {"error": "这是自带音色，不能删除。另存一个名字即可。"})
                except Exception as exc:
                    self._json(500, {"error": str(exc)})

            def _get(self) -> None:
                parsed = urlparse(self.path)
                if parsed.path in ("/", "/index.html", "/compact"):
                    page = COMPACT_PATH if parsed.path == "/compact" else UI_PATH
                    body = page.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if parsed.path == "/api/state":
                    self._json(200, app.state())
                    return
                if parsed.path == "/api/devices":
                    self._json(200, {"devices": app.engine.list_devices()})
                    return
                if parsed.path == "/api/presets":
                    self._json(200, {"presets": app.store.list_presets()})
                    return
                if parsed.path == "/api/levels":
                    self._json(
                        200,
                        {
                            "input": app.engine.input_rms,
                            "output": app.engine.output_rms,
                            "running": app.engine.running,
                            "timbre": app.engine.current_timbre().name,
                            "monitorEnabled": app.monitor_enabled,
                            "monitorLevel": app.monitor_level,
                            "profile": app.profile,
                            "latencyMs": round(app.engine.processor.delay_samples / SAMPLE_RATE * 1000.0, 1),
                            "actualSpeed": round(app.engine.processor.actual_speed, 2),
                            "speedDelayMs": round(app.engine.processor.speed_delay_samples / SAMPLE_RATE * 1000.0, 1),
                        },
                    )
                    return
                if parsed.path == "/api/models":
                    self._json(200, {"models": app.library.list_models(), "voice": app.voice_state()})
                    return
                self._json(404, {"error": "没有这个接口"})

            def _post(self) -> None:
                parsed = urlparse(self.path)
                if parsed.path == "/api/file":
                    self._file()
                    return
                payload = self._body()
                if parsed.path == "/api/start":
                    app.start_from(payload)
                    self._json(200, app.state())
                    return
                if parsed.path == "/api/stop":
                    app.engine.stop()
                    self._json(200, app.state())
                    return
                if parsed.path == "/api/compact":
                    self._json(200, open_compact(app.port))
                    return
                if parsed.path == "/api/preset":
                    self._json(200, app.select_preset(str(payload.get("name", ""))))
                    return
                if parsed.path == "/api/monitor":
                    enabled = bool(payload["enabled"]) if "enabled" in payload else None
                    level = payload.get("level") if "level" in payload else None
                    if enabled is None and level is None:
                        enabled = True
                    self._json(200, app.set_monitor(enabled, level))
                    return
                if parsed.path == "/api/profile":
                    self._json(200, app.set_profile(str(payload.get("profile", ""))))
                    return
                if parsed.path == "/api/measure":
                    self._json(200, app.measure_from(payload))
                    return
                if parsed.path == "/api/models":
                    added = app.library.add(str(payload.get("path", "")))
                    self._json(200, {"model": added})
                    return
                if parsed.path == "/api/voice":
                    app.set_voice(str(payload.get("mode", "")), payload.get("model"))
                    self._json(200, app.voice_state())
                    return
                if parsed.path in ("/api/audition", "/api/presets"):
                    timbre = Timbre.from_dict(payload)
                    if parsed.path == "/api/presets":
                        owner = conflicting_name(app.store.list_presets(), timbre.hotkey, timbre.name)
                        if owner:
                            raise ValueError(f"这个热键已经给了「{owner}」")
                    app.engine.set_timbre(timbre)
                    if parsed.path == "/api/presets":
                        stored = app.store.save_user(timbre)
                        app.settings["lastPreset"] = stored.name
                        save_settings(app.settings)
                        app.refresh_hotkeys()
                        self._json(200, {"preset": stored.to_dict(), "source": "user"})
                        return
                    self._json(200, {"timbre": timbre.to_dict()})
                    return
                self._json(404, {"error": "没有这个接口"})

            def _file(self) -> None:
                length = int(self.headers.get("Content-Length", "0") or 0)
                if length <= 44:
                    raise ValueError("请选 wav 文件")
                if length > 40_000_000:
                    raise ValueError("请选一段小于 40 MB 的 wav")
                raw = self.rfile.read(length)
                wav = app.render_wav(raw)
                self.send_response(200)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Disposition", 'attachment; filename="livetimbre.wav"')
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(wav)))
                self.end_headers()
                self.wfile.write(wav)

            def _body(self) -> dict:
                length = int(self.headers.get("Content-Length", "0") or 0)
                if length > 1_000_000:
                    raise ValueError("文件过大")
                if length <= 0:
                    return {}
                raw = self.rfile.read(length)
                data = json.loads(raw.decode("utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("请求体必须是 JSON 对象")
                return data

            def _json(self, status: int, payload: dict) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        return Handler

    def measure_from(self, payload: dict) -> dict:
        if self.engine.running:
            raise ValueError("先停止直播，再测量嘴到耳")
        if "monitorEnabled" in payload:
            self.monitor_enabled = bool(payload["monitorEnabled"])
        route = self._route()
        listen = _device(payload["inputDevice"]) if "inputDevice" in payload else route["inputDevice"]
        if self.monitor_enabled and "monitorDevice" in payload:
            play = _device(payload["monitorDevice"])
        elif self.monitor_enabled:
            play = route["monitorDevice"]
        elif "outputDevice" in payload:
            play = _device(payload["outputDevice"])
        else:
            play = route["outputDevice"]
        algorithm_ms = self.engine.processor.delay_samples / SAMPLE_RATE * 1000.0
        result = measure_loopback(listen, play, algorithm_ms)
        self.last_measure = result
        return result

    def start_from(self, payload: dict) -> None:
        if self.voice_mode == "model":
            if not self.model_name:
                raise ValueError("要先选择一个模型")
            try:
                readiness = self.library.readiness(self.model_name)
            except KeyError as exc:
                raise ValueError("没有这个模型") from exc
            if not readiness["ready"]:
                raise ValueError(readiness["detail"])
        if "monitorEnabled" in payload:
            self.monitor_enabled = bool(payload["monitorEnabled"])
        chosen = {
            "inputDevice": _device(payload.get("inputDevice", self.settings.get("inputDevice"))),
            "outputDevice": _device(payload.get("outputDevice", self.settings.get("outputDevice"))),
            "monitorDevice": _device(payload.get("monitorDevice", self.settings.get("monitorDevice"))),
        }
        route = plan_route(self.engine.list_devices(), chosen, monitor_enabled=self.monitor_enabled)
        if not route["ready"]:
            raise ValueError(route["message"])
        try:
            self.engine.start(route["inputDevice"], route["outputDevice"], route["monitorDevice"])
        except Exception as exc:
            self.engine.last_error = str(exc)
            raise
        self.settings["inputDevice"] = self.engine.input_device
        self.settings["outputDevice"] = self.engine.output_device
        if self.monitor_enabled:
            self.settings["monitorDevice"] = self.engine.monitor_device
        self.settings["monitorEnabled"] = self.monitor_enabled
        self.settings["lastPreset"] = self.engine.current_timbre().name
        self.settings["voiceMode"] = self.voice_mode
        self.settings["model"] = self.model_name
        save_settings(self.settings)

    def set_voice(self, mode: str, model) -> None:
        mode = _voice_mode(mode)
        if mode == "model":
            if not isinstance(model, str) or not model.strip():
                raise ValueError("要选择一个模型")
            try:
                self.library.get(model.strip())
            except KeyError as exc:
                raise ValueError("没有这个模型") from exc
            self.model_name = model.strip()
        self.voice_mode = mode
        if mode == "parametric":
            self.model_name = ""
        self.settings["voiceMode"] = self.voice_mode
        self.settings["model"] = self.model_name
        save_settings(self.settings)

    def voice_state(self) -> dict:
        selected = None
        if self.model_name:
            try:
                selected = self.library.readiness(self.model_name)
            except KeyError:
                selected = None
        return {"mode": self.voice_mode, "model": selected, "models": self.library.list_models()}

    def _route(self) -> dict:
        chosen = {
            "inputDevice": self.engine.input_device if self.engine.running else self.settings.get("inputDevice"),
            "outputDevice": self.engine.output_device if self.engine.running else self.settings.get("outputDevice"),
            "monitorDevice": self.engine.monitor_device if self.engine.running else self.settings.get("monitorDevice"),
        }
        return plan_route(self.engine.list_devices(), chosen, monitor_enabled=self.monitor_enabled)

    def state(self) -> dict:
        timbre = self.engine.current_timbre()
        latency_ms = round(self.engine.processor.delay_samples / SAMPLE_RATE * 1000.0, 1)
        buffer_ms = round(BLOCK_SIZE / SAMPLE_RATE * 1000.0, 1)
        return {
            "running": self.engine.running,
            "error": self.engine.last_error,
            "timbre": timbre.to_dict(),
            "inputDevice": self.engine.input_device if self.engine.running else self.settings.get("inputDevice"),
            "outputDevice": self.engine.output_device if self.engine.running else self.settings.get("outputDevice"),
            "monitorDevice": self.engine.monitor_device if self.engine.running else self.settings.get("monitorDevice"),
            "sampleRate": SAMPLE_RATE,
            "dsp": self.engine.processor.backend,
            "latencyMs": latency_ms,
            "bufferMs": buffer_ms,
            "ioLatencyMs": self.engine.io_latency_ms if self.engine.running else estimated_io_ms(),
            "hostapi": self.engine.hostapi,
            "levels": {"input": self.engine.input_rms, "output": self.engine.output_rms},
            "route": self._route(),
            "voice": self.voice_state(),
            "monitorEnabled": self.monitor_enabled,
            "monitorLevel": self.monitor_level,
            "profile": self.profile,
            "hotkeys": self.hotkeys.registered,
        }


def _monitor_level(value) -> float:
    try:
        level = float(value)
    except (TypeError, ValueError):
        return 1.0
    if level != level:
        return 1.0
    return float(min(1.0, max(0.0, level)))


def _profile(value) -> str:
    if value == "speech":
        return "speech"
    return "live"


def _voice_mode(value) -> str:
    if value == "model":
        return "model"
    return "parametric"


def _device(value) -> int | None:
    if value is None or value == "":
        return None
    return int(value)
