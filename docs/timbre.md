# 音色文件

一个音色是一组参数，不是一段录音，也不是一个神经网络。实时处理读这些数。

## 保存位置

| 种类 | 路径 | 能否删除 |
| --- | --- | --- |
| 示例 | `src/livetimbre/bundled_presets/*.json` | 随仓库走，接口不能删 |
| 用户 | `%APPDATA%\livetimbre\presets\<名字>.json` | 可以。同名时盖住示例 |
| 上次使用 | `%APPDATA%\livetimbre\settings.json` | 设备 id 和 `lastPreset` |

没有 `APPDATA` 时，用户目录改到 `~/.livetimbre`。

文件名由音色名字得到：去掉 `<>:"/\|?*` 和末尾的点。空了就用 `timbre.json`。名字最长 40 个字符。

列表按示例文件名排序，其余用户音色接在后面。同名用户文件替换那一条，并标 `source: "user"`。

## 字段

```json
{
  "name": "我的口播",
  "pitchSemitones": -2.0,
  "formant": 0.85,
  "gateThresholdDb": -42,
  "lowDb": 1.5,
  "presenceDb": 3.0,
  "highDb": -1.0,
  "mix": 1.0,
  "room": 0.05,
  "edge": 0.1,
  "machine": 0.0,
  "speed": 1.0,
  "compress": 0.3,
  "denoise": 0.0,
  "hotkey": "ctrl+alt+k",
  "note": "连麦用"
}
```

| 字段 | 含义 | 写入时夹取 |
| --- | --- | --- |
| `name` | 必填。空白名字会被拒绝 | 去掉首尾空格，最长 40 |
| `pitchSemitones` | 音高，半音。正数更高 | -16 到 16 |
| `formant` | 共振峰倍率。1 为原来的体型 | 0.5 到 2 |
| `gateThresholdDb` | 噪声门阈值，dBFS | -80 到 -15 |
| `lowDb` | 160 Hz 低架增益 | -12 到 12 |
| `presenceDb` | 3.2 kHz 附近的增益 | -12 到 12 |
| `highDb` | 8 kHz 高架增益 | -12 到 12 |
| `mix` | 湿声比例。0 为干声，1 为完全处理后 | 0 到 1 |
| `room` | 小混响的混合量。0 为干声 | 0 到 0.45 |
| `edge` | 夸张。偶次谐波，用来把可爱推到卡通 | 0 到 1 |
| `machine` | 金属。固定频率的环形调制，机器人用得多。0 是关掉 | 0 到 1 |
| `speed` | 语速。1 是原速，和音高分开。直播里最多再借用 200 毫秒 | 0.8 到 1.25 |
| `compress` | 压缩。0 关掉，1 把忽大忽小的音量拉齐并补一点增益 | 0 到 1 |
| `denoise` | 降噪。0 关掉，1 完全走 RNNoise。放在变调前面 | 0 到 1 |
| `hotkey` | 这个音色自己的全局热键。空字符串表示没有 | 需要 Ctrl 或 Alt，再加一个字母、数字或 F1–F12。`Ctrl+Alt+1` 到 `9` 留给列表顺序，写进去会被清空 |
| `note` | 列表里的一行说明 | 最长 200 |

缺省字段用 `Timbre` 的默认值：音高 0、共振峰 1、噪声门 -50 dB、低频 0、清晰度 0、高频 0、湿声 1、房间 0、压缩 0、降噪 0、金属 0。

读入时还认两个旧名字：`formantShift` 当作 `formant`，`reverbMix` 当作 `room`。写出时只用现在的名字。

`formant` 大于 1，共振峰上移，听感更小、更亮。小于 1 则更宽、更沉。它和音高独立。只加音高、不抬共振峰，声音会尖；两个一起动，体型才跟着变。

## 示例音色

| 文件 | 名字 | 大致参数 |
| --- | --- | --- |
| `01-original.json` | 原声 | 对照你自己的声音 |
| `02-female.json` | 女声 | 音高 +5，共振峰 1.24 |
| `03-male.json` | 男声 | 音高 -6.5，共振峰 0.76 |
| `04-cute.json` | 可爱 | 音高 +9，共振峰 1.5，夸张 0.28 |
| `05-cartoon.json` | 卡通 | 音高 +14，共振峰 1.72，夸张 0.62 |
| `06-mature.json` | 御姐 | 音高 +2.5，共振峰 1.1 |
| `07-uncle.json` | 大叔 | 音高 -8，共振峰 0.7 |
| `08-robot.json` | 机器人 | 音高 -2，共振峰 0.62，金属 0.72 |
| `09-kitten.json` | 小猫 | 音高 +12，共振峰 1.9，夸张 0.42 |

页面在前台时，数字键对应列表从上到下的第 1 到第 9 条。`Ctrl+Alt+1` 到 `9` 在别的软件前面也切这 9 个。`hotkey` 是额外的一把键，保存到本机之后才注册。两把键不要重复。

## settings.json

开始处理或保存音色时写入。设备用整数 id，`null` 表示当时选的是系统默认。

```json
{
  "inputDevice": 0,
  "outputDevice": 10000,
  "monitorDevice": null,
  "monitorEnabled": true,
  "monitorLevel": 1.0,
  "lastPreset": "女声"
}
```

输出 id 的编码见 [HTTP 接口](http-api.md)。这份文件不要放进仓库。
