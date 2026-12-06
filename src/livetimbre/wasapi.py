"""WASAPI shared-mode capture and playback. Device names are the full endpoint names."""

from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes

import numpy as np

_OUTPUT_ID_BASE = 10000
_WAVE_FORMAT_IEEE_FLOAT = 3
_AUDCLNT_STREAMFLAGS_EVENTCALLBACK = 0x00040000
_AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000
_AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM = 0x80000000
_AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY = 0x08000000
_AUDCLNT_BUFFERFLAGS_SILENT = 0x2
_BUFFER_NOT_ALIGNED = 0x88890019
_COINIT_MULTITHREADED = 0
_CLSCTX_ALL = 23
_STGM_READ = 0
_VT_LPWSTR = 31
_DEVICE_STATE_ACTIVE = 0x1
_E_RENDER = 0
_E_CAPTURE = 1
_E_CONSOLE = 0
_WAIT_OBJECT_0 = 0
_WAIT_TIMEOUT = 0x102

_OLE32 = ctypes.oledll.ole32
_KERNEL32 = ctypes.windll.kernel32


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", wintypes.BYTE * 8),
    ]

    def __init__(self, text: str):
        super().__init__()
        if _OLE32.CLSIDFromString(text, ctypes.byref(self)) != 0:
            raise OSError(f"无法解析 {text}")


class WAVEFORMATEX(ctypes.Structure):
    _fields_ = [
        ("wFormatTag", wintypes.WORD),
        ("nChannels", wintypes.WORD),
        ("nSamplesPerSec", wintypes.DWORD),
        ("nAvgBytesPerSec", wintypes.DWORD),
        ("nBlockAlign", wintypes.WORD),
        ("wBitsPerSample", wintypes.WORD),
        ("cbSize", wintypes.WORD),
    ]


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", wintypes.DWORD)]


class AudioClientProperties(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("bIsOffload", wintypes.BOOL),
        ("eCategory", ctypes.c_int),
        ("Options", wintypes.UINT),
    ]


class PROPVARIANT(ctypes.Structure):
    _fields_ = [
        ("vt", wintypes.USHORT),
        ("w1", wintypes.USHORT),
        ("w2", wintypes.USHORT),
        ("w3", wintypes.USHORT),
        ("psz", ctypes.c_void_p),
        ("pad", ctypes.c_void_p),
    ]


_CLSID_ENUMERATOR = GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
_IID_ENUMERATOR = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
_IID_AUDIO_CLIENT = GUID("{1CB9AD4C-DBFA-4c32-B178-C2F568A703B2}")
_IID_AUDIO_CLIENT3 = GUID("{7ED4EE07-8E67-4CD4-8C1A-2B7A5987AD42}")
_IID_CAPTURE = GUID("{C8ADBD64-E71E-48a0-A4DE-185C395CD317}")
_IID_RENDER = GUID("{F294ACFC-3146-4483-A7BF-ADDCA7C260E2}")
_NAME_KEY = PROPERTYKEY(GUID("{A45C254E-DF1C-4EFD-8020-67D146A850E0}"), 14)

_capture_ids: list[str] = []
_render_ids: list[str] = []
_period_ms = 10.0
_render_latency_ms: float | None = None


def list_devices() -> list[dict]:
    global _capture_ids, _render_ids, _period_ms
    _com_init()
    enumerator = _enumerator()
    try:
        captures = _prefer(_endpoints(enumerator, _E_CAPTURE), _default_id(enumerator, _E_CAPTURE))
        renders = _prefer(_endpoints(enumerator, _E_RENDER), _default_id(enumerator, _E_RENDER))
        _capture_ids = [item[0] for item in captures]
        _render_ids = [item[0] for item in renders]
        _period_ms = _default_period_ms(enumerator)
    finally:
        _release(enumerator)
    devices = []
    for index, (_endpoint, name) in enumerate(captures):
        devices.append(_device(index, name, inputs=1, outputs=0))
    for index, (_endpoint, name) in enumerate(renders):
        devices.append(_device(_OUTPUT_ID_BASE + index, name, inputs=0, outputs=2))
    return devices


def shared_period_ms() -> float:
    return _period_ms


def estimated_io_ms() -> float:
    global _render_latency_ms
    if _render_latency_ms is None:
        output = WasapiOutput(None, 48000, 512)
        try:
            output.start()
            _render_latency_ms = float(output.latency_ms)
        except OSError:
            _render_latency_ms = shared_period_ms()
        finally:
            output.stop()
    return round(_render_latency_ms * 2.0, 1)


class WasapiInput:
    def __init__(self, device: int | None, sample_rate: int, block_size: int, target, loopback: bool = False):
        self.loopback = loopback
        if loopback and device is not None and device >= _OUTPUT_ID_BASE:
            device = device - _OUTPUT_ID_BASE
        self.device = device
        self.sample_rate = sample_rate
        self.block_size = block_size
        self.target = target
        self.latency_ms = shared_period_ms()
        self._alive = False
        self._thread: threading.Thread | None = None
        self._wake = threading.Event()
        self.open_error = ""

    def start(self) -> None:
        self._alive = True
        self._thread = threading.Thread(target=self._run, name="livetimbre-wasapi-in", daemon=True)
        self._thread.start()
        if not self._wake.wait(1.0) or not self._alive:
            detail = self.open_error or "WASAPI 麦克风没有打开"
            self.stop()
            raise OSError(detail)

    def stop(self) -> None:
        self._alive = False
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        self._thread = None

    def _run(self) -> None:
        client = None
        service = None
        event = None
        try:
            _com_init()
            flow = _E_RENDER if self.loopback else _E_CAPTURE
            client, service, event, channels, self.latency_ms = _open_stream(
                _endpoint_id(_render_ids if self.loopback else _capture_ids, self.device, flow),
                capture=True,
                sample_rate=self.sample_rate,
                loopback=self.loopback,
            )
            pending = np.zeros(0, dtype=np.float32)
            self._wake.set()
            while self._alive:
                waited = _KERNEL32.WaitForSingleObject(event, 200)
                if waited not in (_WAIT_OBJECT_0, _WAIT_TIMEOUT):
                    break
                pending = _drain_capture(service, channels, pending, self.block_size, self.target, self._alive)
        except Exception as exc:
            self.open_error = str(exc)
            self._alive = False
            self._wake.set()
        finally:
            _release(service)
            if client:
                _call(client, 11, ctypes.c_long)(client)
                _release(client)
            if event:
                _KERNEL32.CloseHandle(event)
            _OLE32.CoUninitialize()


class WasapiOutput:
    def __init__(self, device: int | None, sample_rate: int, block_size: int):
        self.device = None if device is None else device - _OUTPUT_ID_BASE
        self.sample_rate = sample_rate
        self.block_size = block_size
        self.latency_ms = shared_period_ms()
        self._pending = np.zeros(0, dtype=np.float32)
        self._lock = threading.Lock()
        self._alive = False
        self._thread: threading.Thread | None = None
        self._wake = threading.Event()

    def start(self) -> None:
        self._alive = True
        self._thread = threading.Thread(target=self._run, name="livetimbre-wasapi-out", daemon=True)
        self._thread.start()
        if not self._wake.wait(1.0) or not self._alive:
            self.stop()
            raise OSError("WASAPI 播放没有打开")

    def write(self, block: np.ndarray) -> None:
        mono = np.asarray(block, dtype=np.float32).reshape(-1)
        if mono.shape[0] != self.block_size or not self._alive:
            return
        with self._lock:
            self._pending = np.concatenate((self._pending, np.ascontiguousarray(mono)))
            extra = self._pending.shape[0] - self.block_size * 4
            if extra > 0:
                self._pending = self._pending[extra:]

    def stop(self) -> None:
        self._alive = False
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        self._thread = None

    def _run(self) -> None:
        client = None
        service = None
        event = None
        try:
            _com_init()
            endpoint = _endpoint_id(_render_ids, self.device, _E_RENDER)
            client, service, event, channels, self.latency_ms = _open_stream(
                endpoint,
                capture=False,
                sample_rate=self.sample_rate,
            )
            self._wake.set()
            while self._alive:
                waited = _KERNEL32.WaitForSingleObject(event, 200)
                if waited not in (_WAIT_OBJECT_0, _WAIT_TIMEOUT):
                    break
                _fill_render(client, service, channels, self._lock, self)
        except Exception:
            self._alive = False
            self._wake.set()
        finally:
            _release(service)
            if client:
                _call(client, 11, ctypes.c_long)(client)
                _release(client)
            if event:
                _KERNEL32.CloseHandle(event)
            _OLE32.CoUninitialize()


def _device(device_id: int, name: str, inputs: int, outputs: int) -> dict:
    return {
        "id": device_id,
        "name": name,
        "inputs": inputs,
        "outputs": outputs,
        "defaultSampleRate": 48000.0,
        "hostapi": "WASAPI",
        "defaultInput": False,
        "defaultOutput": False,
    }


def _prefer(endpoints: list[tuple[str, str]], default_id: str) -> list[tuple[str, str]]:
    return sorted(endpoints, key=lambda item: 0 if item[0] == default_id else 1)


def _default_id(enumerator, flow: int) -> str:
    device = ctypes.c_void_p()
    code = _call(enumerator, 4, ctypes.c_long, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(
        enumerator, flow, _E_CONSOLE, ctypes.byref(device)
    )
    if code:
        return ""
    try:
        return _device_id(device)
    finally:
        _release(device)


def _endpoints(enumerator, flow: int) -> list[tuple[str, str]]:
    collection = ctypes.c_void_p()
    _check(
        _call(enumerator, 3, ctypes.c_long, ctypes.c_int, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p))(
            enumerator, flow, _DEVICE_STATE_ACTIVE, ctypes.byref(collection)
        ),
        "枚举音频设备",
    )
    try:
        count = wintypes.UINT()
        _check(_call(collection, 3, ctypes.c_long, ctypes.POINTER(wintypes.UINT))(collection, ctypes.byref(count)), "读取设备数量")
        found = []
        for index in range(int(count.value)):
            device = ctypes.c_void_p()
            if _call(collection, 4, ctypes.c_long, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p))(
                collection, index, ctypes.byref(device)
            ):
                continue
            endpoint = _device_id(device)
            name = _friendly_name(device) or endpoint
            found.append((endpoint, name))
            _release(device)
        return found
    finally:
        _release(collection)


def _default_period_ms(enumerator) -> float:
    device = ctypes.c_void_p()
    code = _call(enumerator, 4, ctypes.c_long, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(
        enumerator, _E_RENDER, _E_CONSOLE, ctypes.byref(device)
    )
    if code:
        return 10.0
    client = None
    try:
        client = _activate(device, _IID_AUDIO_CLIENT)
        default = ctypes.c_longlong()
        minimum = ctypes.c_longlong()
        if _call(client, 9, ctypes.c_long, ctypes.POINTER(ctypes.c_longlong), ctypes.POINTER(ctypes.c_longlong))(
            client, ctypes.byref(default), ctypes.byref(minimum)
        ):
            return 10.0
        return max(int(default.value), 0) / 10_000.0
    finally:
        _release(client)
        _release(device)


def _endpoint_id(cache: list[str], device: int | None, flow: int) -> str | None:
    if device is None:
        return None
    if not cache:
        list_devices()
    if device < 0 or device >= len(cache):
        raise OSError("没有这个 WASAPI 设备")
    return cache[device]


def _open_stream(endpoint_id: str | None, capture: bool, sample_rate: int, loopback: bool = False):
    device = _endpoint_device(endpoint_id, _E_RENDER if loopback or not capture else _E_CAPTURE)
    client, newer = _activate_audio(device)
    _release(device)
    if newer and not loopback:
        _prefer_voice(client)
    event = _KERNEL32.CreateEventW(None, False, False, None)
    mix = _mix_format(client)
    try:
        if loopback and mix is not None:
            _initialize_loopback(client, mix, event)
        elif mix is not None and newer:
            try:
                _initialize_low_latency(client, mix, event)
            except OSError:
                _initialize(client, _float_format(sample_rate, 1 if capture else 2), event)
        else:
            _initialize(client, _float_format(sample_rate, 1 if capture else 2), event)
    except OSError:
        _KERNEL32.CloseHandle(event)
        _release(client)
        raise
    finally:
        if mix is not None:
            _OLE32.CoTaskMemFree(mix)
    channels = _stream_channels(client)
    service = ctypes.c_void_p()
    iid = _IID_CAPTURE if capture or loopback else _IID_RENDER
    _check(
        _call(client, 14, ctypes.c_long, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))(
            client, ctypes.byref(iid), ctypes.byref(service)
        ),
        "取得音频缓冲",
    )
    _check(_call(client, 10, ctypes.c_long)(client), "开始 WASAPI")
    frames = wintypes.UINT()
    _call(client, 4, ctypes.c_long, ctypes.POINTER(wintypes.UINT))(client, ctypes.byref(frames))
    stream = ctypes.c_longlong()
    _call(client, 5, ctypes.c_long, ctypes.POINTER(ctypes.c_longlong))(client, ctypes.byref(stream))
    buffer_ms = int(frames.value) / float(sample_rate) * 1000.0
    latency_ms = max(int(stream.value), 0) / 10_000.0 + buffer_ms
    return client, service, event, channels, latency_ms


def _activate_audio(device):
    try:
        return _activate(device, _IID_AUDIO_CLIENT3), True
    except OSError:
        return _activate(device, _IID_AUDIO_CLIENT), False


def _prefer_voice(client) -> None:
    properties = AudioClientProperties()
    properties.cbSize = ctypes.sizeof(properties)
    properties.eCategory = 3
    _call(
        client,
        16,
        ctypes.c_long,
        ctypes.POINTER(AudioClientProperties),
    )(client, ctypes.byref(properties))


def _mix_format(client):
    mix = ctypes.c_void_p()
    if _call(client, 8, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))(client, ctypes.byref(mix)) or not mix:
        return None
    return mix


def _stream_channels(client) -> int:
    mix = _mix_format(client)
    if mix is None:
        return 2
    try:
        return int(ctypes.cast(mix, ctypes.POINTER(WAVEFORMATEX)).contents.nChannels) or 2
    finally:
        _OLE32.CoTaskMemFree(mix)


def _initialize_loopback(client, mix, event) -> None:
    flags = _AUDCLNT_STREAMFLAGS_EVENTCALLBACK | _AUDCLNT_STREAMFLAGS_LOOPBACK
    raw = _call(
        client,
        3,
        ctypes.c_long,
        ctypes.c_int,
        wintypes.DWORD,
        ctypes.c_longlong,
        ctypes.c_longlong,
        ctypes.c_void_p,
        ctypes.c_void_p,
    )(client, 0, flags, 0, 0, mix, None) & 0xFFFFFFFF
    if raw:
        raise OSError(f"回环初始化失败 ({raw:#010x})")
    _check(_call(client, 13, ctypes.c_long, wintypes.HANDLE)(client, event), "设置 WASAPI 事件")


def _initialize_low_latency(client, mix, event) -> None:
    default = wintypes.UINT()
    fundamental = wintypes.UINT()
    minimum = wintypes.UINT()
    maximum = wintypes.UINT()
    code = _call(
        client,
        18,
        ctypes.c_long,
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.UINT),
        ctypes.POINTER(wintypes.UINT),
        ctypes.POINTER(wintypes.UINT),
        ctypes.POINTER(wintypes.UINT),
    )(client, mix, ctypes.byref(default), ctypes.byref(fundamental), ctypes.byref(minimum), ctypes.byref(maximum))
    if code:
        raise OSError(f"读取引擎周期失败 ({code & 0xFFFFFFFF:#010x})")
    period = max(int(minimum.value), int(fundamental.value), 1)
    step = max(int(fundamental.value), 1)
    if period % step:
        period += step - (period % step)
    flags = _AUDCLNT_STREAMFLAGS_EVENTCALLBACK
    raw = _call(
        client,
        20,
        ctypes.c_long,
        wintypes.DWORD,
        wintypes.UINT,
        ctypes.c_void_p,
        ctypes.c_void_p,
    )(client, flags, period, mix, None) & 0xFFFFFFFF
    if raw:
        raise OSError(f"短周期初始化失败 ({raw:#010x})")
    _check(_call(client, 13, ctypes.c_long, wintypes.HANDLE)(client, event), "设置 WASAPI 事件")


def _initialize(client, layout: WAVEFORMATEX, event) -> int:
    flags = _AUDCLNT_STREAMFLAGS_EVENTCALLBACK | _AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM | _AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY
    duration = 0
    for _ in range(2):
        code = _call(
            client,
            3,
            ctypes.c_long,
            ctypes.c_int,
            wintypes.DWORD,
            ctypes.c_longlong,
            ctypes.c_longlong,
            ctypes.POINTER(WAVEFORMATEX),
            ctypes.c_void_p,
        )(client, 0, flags, duration, 0, ctypes.byref(layout), None)
        raw = code & 0xFFFFFFFF
        if raw == 0:
            _check(_call(client, 13, ctypes.c_long, wintypes.HANDLE)(client, event), "设置 WASAPI 事件")
            return duration
        if raw != _BUFFER_NOT_ALIGNED:
            raise OSError(f"初始化 WASAPI 失败 ({raw:#010x})")
        frames = wintypes.UINT()
        _check(_call(client, 4, ctypes.c_long, ctypes.POINTER(wintypes.UINT))(client, ctypes.byref(frames)), "读取缓冲长度")
        duration = int(10_000_000 * int(frames.value) / max(int(layout.nSamplesPerSec), 1))
        _check(_call(client, 12, ctypes.c_long)(client), "重置 WASAPI")
    raise OSError("WASAPI 缓冲长度没有对齐")


def _drain_capture(service, channels: int, pending: np.ndarray, block_size: int, target, alive: bool) -> np.ndarray:
    while alive:
        packet = wintypes.UINT()
        if _call(service, 5, ctypes.c_long, ctypes.POINTER(wintypes.UINT))(service, ctypes.byref(packet)) or packet.value == 0:
            return pending
        data = ctypes.c_void_p()
        frames = wintypes.UINT()
        flags = wintypes.DWORD()
        code = _call(
            service,
            3,
            ctypes.c_long,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(wintypes.UINT),
            ctypes.POINTER(wintypes.DWORD),
            ctypes.c_void_p,
            ctypes.c_void_p,
        )(service, ctypes.byref(data), ctypes.byref(frames), ctypes.byref(flags), None, None)
        if code:
            return pending
        count = int(frames.value)
        if count and data:
            samples = np.ctypeslib.as_array(
                ctypes.cast(data, ctypes.POINTER(ctypes.c_float)),
                shape=(count * int(channels),),
            ).copy()
            if int(channels) > 1:
                samples = samples.reshape(count, int(channels)).mean(axis=1)
            pending = np.concatenate((pending, samples))
        _call(service, 4, ctypes.c_long, wintypes.UINT, wintypes.DWORD)(service, count, 0)
        while pending.shape[0] >= block_size:
            _offer(target, np.ascontiguousarray(pending[:block_size]))
            pending = pending[block_size:]
    return pending


def _fill_render(client, service, channels: int, lock: threading.Lock, output: WasapiOutput) -> None:
    padding = wintypes.UINT()
    if _call(client, 6, ctypes.c_long, ctypes.POINTER(wintypes.UINT))(client, ctypes.byref(padding)):
        return
    total = wintypes.UINT()
    if _call(client, 4, ctypes.c_long, ctypes.POINTER(wintypes.UINT))(client, ctypes.byref(total)):
        return
    available = int(total.value) - int(padding.value)
    if available <= 0:
        return
    data = ctypes.c_void_p()
    if _call(service, 3, ctypes.c_long, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p))(service, available, ctypes.byref(data)):
        return
    with lock:
        have = min(available, int(output._pending.shape[0]))
        piece = output._pending[:have].copy() if have else np.zeros(0, dtype=np.float32)
        output._pending = output._pending[have:]
    target = np.ctypeslib.as_array(ctypes.cast(data, ctypes.POINTER(ctypes.c_float)), shape=(available * int(channels),))
    target[:] = 0
    if have == 0:
        _call(service, 4, ctypes.c_long, wintypes.UINT, wintypes.DWORD)(service, available, _AUDCLNT_BUFFERFLAGS_SILENT)
        return
    clipped = np.clip(piece, -1.0, 1.0)
    if int(channels) == 1:
        target[:have] = clipped
    else:
        for channel in range(int(channels)):
            target[channel : have * int(channels) : int(channels)] = clipped
    _call(service, 4, ctypes.c_long, wintypes.UINT, wintypes.DWORD)(service, available, 0)


def _float_format(sample_rate: int, channels: int) -> WAVEFORMATEX:
    layout = WAVEFORMATEX()
    layout.wFormatTag = _WAVE_FORMAT_IEEE_FLOAT
    layout.nChannels = channels
    layout.nSamplesPerSec = sample_rate
    layout.wBitsPerSample = 32
    layout.nBlockAlign = channels * 4
    layout.nAvgBytesPerSec = sample_rate * layout.nBlockAlign
    layout.cbSize = 0
    return layout


def _endpoint_device(endpoint_id: str | None, flow: int):
    enumerator = _enumerator()
    device = ctypes.c_void_p()
    try:
        if endpoint_id is None:
            _check(
                _call(enumerator, 4, ctypes.c_long, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(
                    enumerator, flow, _E_CONSOLE, ctypes.byref(device)
                ),
                "打开默认设备",
            )
        else:
            _check(
                _call(enumerator, 5, ctypes.c_long, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p))(
                    enumerator, endpoint_id, ctypes.byref(device)
                ),
                "打开音频设备",
            )
        return device
    finally:
        _release(enumerator)


def _friendly_name(device) -> str:
    store = ctypes.c_void_p()
    if _call(device, 4, ctypes.c_long, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p))(device, _STGM_READ, ctypes.byref(store)):
        return ""
    value = PROPVARIANT()
    try:
        if _call(store, 5, ctypes.c_long, ctypes.POINTER(PROPERTYKEY), ctypes.POINTER(PROPVARIANT))(
            store, ctypes.byref(_NAME_KEY), ctypes.byref(value)
        ):
            return ""
        if value.vt != _VT_LPWSTR or not value.psz:
            return ""
        return ctypes.wstring_at(value.psz)
    finally:
        _OLE32.PropVariantClear(ctypes.byref(value))
        _release(store)


def _device_id(device) -> str:
    text = ctypes.c_void_p()
    if _call(device, 5, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))(device, ctypes.byref(text)):
        return ""
    try:
        return ctypes.wstring_at(text) if text else ""
    finally:
        if text:
            _OLE32.CoTaskMemFree(text)


def _activate(device, iid: GUID):
    client = ctypes.c_void_p()
    _check(
        _call(device, 3, ctypes.c_long, ctypes.POINTER(GUID), wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
            device, ctypes.byref(iid), _CLSCTX_ALL, None, ctypes.byref(client)
        ),
        "激活音频客户端",
    )
    return client


def _enumerator():
    pointer = ctypes.c_void_p()
    _check(
        _OLE32.CoCreateInstance(
            ctypes.byref(_CLSID_ENUMERATOR),
            None,
            _CLSCTX_ALL,
            ctypes.byref(_IID_ENUMERATOR),
            ctypes.byref(pointer),
        ),
        "创建音频枚举器",
    )
    return pointer


def _offer(target, block: np.ndarray) -> None:
    if target.full():
        try:
            target.get_nowait()
        except Exception:
            pass
    try:
        target.put_nowait(block)
    except Exception:
        pass


def _com_init() -> None:
    code = _OLE32.CoInitializeEx(None, _COINIT_MULTITHREADED) & 0xFFFFFFFF
    if code not in (0, 1, 0x80010106):
        raise OSError(f"COM 初始化失败 ({code:#010x})")


def _call(iface, index: int, restype, *argtypes):
    table = ctypes.cast(iface, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(table[index])


def _check(code, action: str) -> None:
    raw = code & 0xFFFFFFFF
    if raw not in (0, 1):
        raise OSError(f"{action}失败 ({raw:#010x})")


def _release(iface) -> None:
    if iface:
        _call(iface, 2, ctypes.c_ulong)(iface)


def _configure() -> None:
    _OLE32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    _OLE32.CoInitializeEx.restype = ctypes.c_long
    _OLE32.CoUninitialize.argtypes = []
    _OLE32.CoCreateInstance.argtypes = [
        ctypes.POINTER(GUID),
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(GUID),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    _OLE32.CoCreateInstance.restype = ctypes.c_long
    _OLE32.CLSIDFromString.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(GUID)]
    _OLE32.CLSIDFromString.restype = ctypes.c_long
    _OLE32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    _OLE32.PropVariantClear.argtypes = [ctypes.c_void_p]
    _OLE32.PropVariantClear.restype = ctypes.c_long
    _KERNEL32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    _KERNEL32.CreateEventW.restype = wintypes.HANDLE
    _KERNEL32.CloseHandle.argtypes = [wintypes.HANDLE]
    _KERNEL32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _KERNEL32.WaitForSingleObject.restype = wintypes.DWORD


_configure()
