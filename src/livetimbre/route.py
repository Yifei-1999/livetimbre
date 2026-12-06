"""Pick the stream microphone for the user.

LiveTimbre writes to the virtual cable's playback end. Streaming software
records the matching capture end. A physical microphone stays the input.
"""

from __future__ import annotations


def plan_route(devices: list[dict], chosen: dict | None = None, *, monitor_enabled: bool = True) -> dict:
    chosen = chosen or {}
    playback = _stream_playback(devices)
    capture = _stream_capture(devices)
    output_id, ready, message = _output(devices, chosen.get("outputDevice"), playback, capture)
    monitor = None
    if monitor_enabled:
        monitor = _chosen_or(devices, chosen.get("monitorDevice"), "outputs", _monitor(devices, playback))
    return {
        "ready": ready,
        "outputDevice": output_id,
        "inputDevice": _chosen_or(devices, chosen.get("inputDevice"), "inputs", _physical_input(devices)),
        "monitorDevice": monitor,
        "playbackName": playback["name"] if playback else "",
        "captureName": capture["name"] if capture else "",
        "message": message,
    }


def _output(devices: list[dict], chosen, playback: dict | None, capture: dict | None) -> tuple[int | None, bool, str]:
    if chosen is not None and _find(devices, chosen, "outputs") is not None:
        return int(chosen), True, "使用已选择的输出设备。"
    if playback is not None:
        capture_name = capture["name"] if capture else "虚拟声卡的采集端"
        return (
            int(playback["id"]),
            True,
            f"推流输出已选「{playback['name']}」。直播软件的麦克风选「{capture_name}」。",
        )
    return (
        None,
        False,
        "还没有可用的虚拟麦克风。装好虚拟声卡后会自动选为推流输出，不用自己在设备列表里找。",
    )


def _chosen_or(devices: list[dict], chosen, kind: str, automatic: dict | None) -> int | None:
    if chosen is not None and _find(devices, chosen, kind) is not None:
        return int(chosen)
    if automatic is None:
        return None
    return int(automatic["id"])


def _stream_playback(devices: list[dict]) -> dict | None:
    for device in _outputs(devices):
        name = _name(device)
        if "cable input" in name or "cable in" in name:
            return device
        if _voicemeeter(name) and "input" in name:
            return device
    return None


def _stream_capture(devices: list[dict]) -> dict | None:
    for device in _inputs(devices):
        name = _name(device)
        if "cable output" in name or "cable out" in name:
            return device
        if _voicemeeter(name) and "output" in name:
            return device
    return None


def _physical_input(devices: list[dict]) -> dict | None:
    candidates = [device for device in _inputs(devices) if not _rejected_input(_name(device))]
    for device in candidates:
        if any(word in _name(device) for word in ("麦克风", "microphone", "话筒", "mic")):
            return device
    return candidates[0] if candidates else None


def _monitor(devices: list[dict], playback: dict | None) -> dict | None:
    playback_id = None if playback is None else playback["id"]
    candidates = [device for device in _outputs(devices) if device["id"] != playback_id and not _virtual_playback(_name(device))]
    for word in ("耳机", "headphone", "扬声器", "speaker", "realtek"):
        for device in candidates:
            if word in _name(device):
                return device
    return candidates[0] if candidates else None


def _rejected_input(name: str) -> bool:
    if "cable output" in name or "cable out" in name:
        return True
    if _voicemeeter(name) and "output" in name:
        return True
    return any(word in name for word in ("stereo mix", "立体声混音", "what u hear", "波形输出"))


def _virtual_playback(name: str) -> bool:
    return "cable input" in name or "cable in" in name or (_voicemeeter(name) and "input" in name)


def _voicemeeter(name: str) -> bool:
    return "voicemeeter" in name or "voice meeter" in name


def _find(devices: list[dict], device_id, kind: str) -> dict | None:
    for device in devices:
        if int(device["id"]) == int(device_id) and int(device.get(kind, 0)) > 0:
            return device
    return None


def _inputs(devices: list[dict]) -> list[dict]:
    return [device for device in devices if int(device.get("inputs", 0)) > 0 and int(device.get("outputs", 0)) == 0]


def _outputs(devices: list[dict]) -> list[dict]:
    return [device for device in devices if int(device.get("outputs", 0)) > 0 and int(device.get("inputs", 0)) == 0]


def _name(device: dict) -> str:
    return str(device.get("name", "")).casefold()
