# HTTP 接口

基址 `http://127.0.0.1:8731`。只接受本机连接。请求和响应都是 JSON，UTF-8。`Content-Type` 为 `application/json; charset=utf-8`。页面和接口都带 `Cache-Control: no-store`。

错误体：

```json
{ "error": "说明" }
```

| 状态 | 何时 |
| --- | --- |
| 400 | JSON 不合法、缺音色名字、请求体超过 1 MB |
| 404 | 路径不对，或试图删除仓库自带音色 |
| 500 | 打开设备失败，或其他未分类错误 |

## GET /

返回 `src/livetimbre/ui/index.html`。

## GET /api/state

当前是否在跑、上次错误、当前音色、设备、采样率和电平。

```json
{
  "running": false,
  "error": "",
  "timbre": { "name": "原声", "pitchSemitones": 0, "formant": 1 },
  "inputDevice": null,
  "outputDevice": null,
  "monitorDevice": null,
  "sampleRate": 48000,
  "dsp": "rust",
  "latencyMs": 40.0,
  "bufferMs": 10.7,
  "ioLatencyMs": 44.0,
  "hostapi": "WASAPI",
  "levels": { "input": 0.0, "output": 0.0 }
}
```

未运行时，三个设备字段来自 `settings.json`。运行中来自正在使用的设备。`route` 是自动选中的虚拟麦方案：有虚拟声卡时 `ready` 为真，并把推流输出指到它的播放端。`voice.mode` 为 `parametric` 或 `model`。

## GET /api/models

列出本机模型库。权重大小不进这个接口，只返回名字、种类和路径。

## POST /api/models

```json
{ "path": "D:\\voices\\角色.pth" }
```

记下已有的 `.pth` 或 `.onnx` 文件，不复制权重。

## POST /api/voice

```json
{ "mode": "model", "model": "角色" }
```

`mode` 为 `parametric` 时回到参数音色。模型还不能推理时，可以记下选择，但 `POST /api/start` 会拒绝，避免直播间听到的仍是参数音色。

`latencyMs` 是相位声码器的算法延迟。`bufferMs` 是一块音频的时长。

## GET /api/devices

```json
{
  "devices": [
    {
      "id": 0,
      "name": "麦克风",
      "inputs": 2,
      "outputs": 0,
      "defaultSampleRate": 48000,
      "hostapi": "WASAPI",
      "defaultInput": false,
      "defaultOutput": false
    }
  ]
}
```

输入设备的 `id` 从 0 起。输出设备的 `id` 是 `10000 + 枚举序号`，默认输出排在最前。名字是 WASAPI 端点全名。页面用 `inputs` / `outputs` 决定一张设备进哪个下拉框。

## GET /api/presets

```json
{ "presets": [ { "name": "原声", "source": "bundled", "pitchSemitones": 0 } ] }
```

每项是音色字段加上 `source`：`bundled` 或 `user`。顺序见 [架构](architecture.md)。

## GET /api/levels

供电平条轮询，大约每 120 ms 一次。

```json
{ "input": 0.01, "output": 0.02, "running": true, "timbre": "原声", "monitorEnabled": true, "monitorLevel": 1.0, "actualSpeed": 1.0, "speedDelayMs": 0.0 }
```

数值是最近一块的 RMS，线性幅度，不是 dB。静音时接近 0。

## POST /api/start

打开采集和播放。已经在跑时会先停再开。成功和失败都尽量在响应里给出状态；打开设备失败时 HTTP 500，正文 `error` 为 WASAPI 的说明。成功后把设备写进 `settings.json`。

```json
{
  "inputDevice": 0,
  "outputDevice": 10000,
  "monitorDevice": 10001
}
```

缺省字段沿用上次保存的值。`null` 或 `""` 表示系统默认。监听和输出是同一个 id 时不另开一路。

响应体与 `GET /api/state` 相同。

## GET /compact

直播用的小页面。显示当前音色，并提供预设、耳返、开始和停止。

## POST /api/compact

打开小窗并把它置顶。没有请求体。

```json
{ "message": "小窗已置顶。直播时可以留在画面上。", "topmost": true }
```

## POST /api/preset

按名字切换已有预设，并记住 `lastPreset`。

```json
{ "name": "女声" }
```

响应体与 `GET /api/state` 相同。

## POST /api/profile

切换音质档。`live` 是低延迟档，分析窗大约 40 ms，夸张和降噪跟着旋钮。`speech` 是口播档，分析窗大约 80 ms，夸张不生效，降噪至少轻轻开着。选择写进 `settings.json` 的 `profile`。直播中切换会立刻换分析窗。

```json
{ "profile": "speech" }
```

响应体与 `GET /api/state` 相同，`profile` 为 `live` 或 `speech`。`GET /api/levels` 也带 `profile` 和 `latencyMs`。

## POST /api/monitor

直播过程中开关耳返，或只改耳返音量。`enabled` 为 false 时关掉监听那一路，推流输出保持不动。`level` 是 0 到 1，只乘在耳机那一路上。只传其中一个字段时，另一个保持原样。

```json
{ "enabled": false, "level": 0.4 }
```

## POST /api/measure

直播没在跑时，从耳返设备放一段约 60 ms 的测试音，再用麦克风对齐。测完就关掉设备。正在直播时返回 400。

```json
{ "inputDevice": 0, "monitorDevice": 10000, "monitorEnabled": true }
```

听到时返回 `heard: true`、`mouthToEarMs`、`loopMs`、`algorithmMs` 和一句 `detail`。能对上播放端回环时还有 `engineMs`（Windows 缓冲）和 `hardwareMs`（耳机和空气）。麦克风没收回来时 `heard` 为 false。

## POST /api/file

正文是整段 wav，最大 40 MB。用当前参数音色和音质档处理，响应是 16 位、48000 Hz、单声道 wav。不打开麦克风。模型音色还不能处理文件，会返回 400。语速作用在整段上，文件会变长或变短，不受直播里 200 ms 的限制。

## POST /api/stop

停止采集和播放。响应体与 `GET /api/state` 相同。

## POST /api/audition

把正文解析成音色并立刻交给处理线程，不写盘。滑块大约每 50 ms 送一次。字段见 [音色文件](timbre.md)。响应：

```json
{ "timbre": { "name": "女声", "pitchSemitones": 5.0 } }
```

返回的是夹取之后的值。

## POST /api/presets

与试听相同的 JSON。额外写入 `%APPDATA%\livetimbre\presets\<名字>.json`，并把 `settings.json` 的 `lastPreset` 设为这个名字。同名用户文件会被覆盖。

```json
{ "preset": { "name": "我的口播" }, "source": "user" }
```

## DELETE /api/presets?name=我的口播

删除用户目录里的同名文件。名字做 URL 编码。仓库示例没有对应文件，返回 404：`这是自带音色，不能删除。另存一个名字即可。`

```json
{ "ok": true }
```
