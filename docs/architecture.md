# 架构

一个进程。页面通过本机 HTTP 改参数，音频在另一条线程里按块处理。

```mermaid
flowchart LR
  mic["麦克风 WASAPI"] --> queue["输入队列"]
  queue --> worker["处理线程"]
  ui["index.html"] --> http["127.0.0.1:8731"]
  http --> engine["AudioEngine 当前音色"]
  engine --> worker
  worker --> vocoder["VoiceProcessor"]
  vocoder --> out["播放设备"]
  vocoder --> mon["监听设备"]
```

监听设备和播放设备相同时只开一路输出。设备 id 为 `null` 时用 WASAPI 的默认控制台端点。

## 模块

| 模块 | 职责 |
| --- | --- |
| `__main__` | 解析参数，打开窗口，把请求交给 `AppServer` |
| `server` | `ThreadingHTTPServer`。读静态页，转发开始/停止、试听、保存 |
| `engine` | 持有当前 `Timbre`。采集回调只入队，处理在 `livetimbre-audio` 线程 |
| `winmm` | `waveIn` / `waveOut`。回调里只拷贝满块，重活不放在系统回调里 |
| `processor` | 有状态的 DSP。块与块之间保留相位、噪声门包络、均衡和房间尾音 |
| `presets` | 仓库示例和用户 JSON 合并成一份列表。同名时用户文件盖住示例 |

`set_timbre` 只替换一个不可变的 `Timbre`。处理线程每块开始时在锁里取出引用，锁不覆盖 `process()`。

## 音频格式

| 常量 | 值 | 位置 |
| --- | --- | --- |
| `SAMPLE_RATE` | 48000 | `processor.py` |
| `BLOCK_SIZE` | 512 帧，约 10.7 ms | 同上 |
| `FFT_SIZE` | 1024 | 同上 |
| `HOP` | 256，4 倍重叠 | 同上 |
| 包络平滑宽度 | 380 Hz | `PhaseVocoder._envelope_width_hz` |
| 声卡 | WASAPI 共享模式，一段设备周期 | `wasapi.py` |

采集和播放都是 32-bit float。处理用单声道 `float32`，幅度约在 -1 到 1。播放复制到各个声道。

输入队列最多 2 块。满了就丢掉最旧的一块，避免采集线程被处理拖住。

## 处理器

`VoiceProcessor.process` 对每一块：

1. 把音高、共振峰、语速、清晰度、湿声、房间、夸张各朝目标拉近 45%。语速离开 1 时，多出来的样本最多再留 200 ms。
2. `NoiseGate`：包络高于阈值就打开，低于阈值 6 dB 才关上。
3. 音高和共振峰。编译出 `livetimbre_dsp.dll` 时走 Signalsmith Stretch；没有这个库时走 `PhaseVocoder`。相位声码器分析相位偏差，把谐波残余按音高移到新的频率箱，再乘上按共振峰倍率挪过的谱包络。音高算法是 Stephan Bernsee 公开发表的相位声码器，实现是本仓库自己的。
4. `PeakingEQ`：3.2 kHz 附近的一个峰。增益接近 0 dB 时直接跳过。
5. 夸张：少量偶次谐波。可爱用低一点的量，卡通用高一点的量。
6. `SmallRoom`：大约 28 ms 的阻尼延迟。`room` 为 0 时输出等于输入，延迟线仍在更新。
7. 干声经过 `delay_samples` 再与湿声按 `mix` 相加。
8. 峰值超过 0.98 时按比例拉回。

界面上的「算法延迟」是冲激响应主峰的位置。「声卡」是采集和播放两端 WASAPI 流延迟加缓冲。「缓冲」是一块送进处理器的时长。处理队列最多再留 2 块。

共振峰倍率 1 表示嘴型大小维持原样，音高仍然可以变。大于 1 把谱包络往高频搬，听感更小、更亮。包络用 380 Hz 滑动平均，为的是跟上声道形状，又把谐波留在残余里，避免纯音的音高被包络吃掉。

## 音色从哪来

启动时读 `%APPDATA%\livetimbre\settings.json` 的 `lastPreset`。没有这个名字，或者文件已经删了，就回退到仓库里的「原声」。

列表示例在前，其余用户音色按文件名接在后面。同名用户文件替换示例，`source` 标成 `user`。删除只删用户目录里的文件，示例仍在。

## 和参考项目的关系

[w-okada/voice-changer](https://github.com/w-okada/voice-changer) 提供了本机实时变声的常用形状：本地服务、设备分开、直通（这里是湿声比例）、设置落在本机、音频分块。LiveTimbre 没有它的模型服务和 Socket.IO。

[Signalsmith Stretch](https://github.com/Signalsmith-Audio/signalsmith-stretch) 把音高和共振峰分成两个控制量。预设里是同样的两个字段。`engine/third_party` 带上它的头文件，Rust 引擎编译后由 Python 加载。
