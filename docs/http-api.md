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
  "latencyMs": 16.0,
  "bufferMs": 21.3,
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
      "hostapi": "WinMM",
      "defaultInput": false,
      "defaultOutput": false
    }
  ]
}
```

输入设备的 `id` 从 0 起。输出设备的 `id` 是 `10000 + waveOut 序号`。名字最长 31 个字符，这是 Windows 波形接口的上限。页面用 `inputs` / `outputs` 决定一张设备进哪个下拉框。

## GET /api/presets

```json
{ "presets": [ { "name": "原声", "source": "bundled", "pitchSemitones": 0 } ] }
```

每项是音色字段加上 `source`：`bundled` 或 `user`。顺序见 [架构](architecture.md)。

## GET /api/levels

供电平条轮询，大约每 120 ms 一次。

```json
{ "input": 0.01, "output": 0.02, "running": true }
```

数值是最近一块的 RMS，线性幅度，不是 dB。静音时接近 0。

## POST /api/start

打开采集和播放。已经在跑时会先停再开。成功和失败都尽量在响应里给出状态；打开设备失败时 HTTP 500，正文 `error` 为波形接口的说明。成功后把设备写进 `settings.json`。

```json
{
  "inputDevice": 0,
  "outputDevice": 10000,
  "monitorDevice": 10001
}
```

缺省字段沿用上次保存的值。`null` 或 `""` 表示系统默认。监听和输出是同一个 id 时不另开一路。

响应体与 `GET /api/state` 相同。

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
