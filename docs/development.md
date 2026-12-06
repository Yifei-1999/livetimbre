# 开发指南

64 位 Windows，Python 3.11 或更新。采集和播放走 WASAPI 共享模式。音高和共振峰在 `engine/`，用 Rust 和 Signalsmith Stretch；没编译这个库时，自动退回 Python 相位声码器。

## 跑起来

```powershell
cd C:\Users\User\livetimbre
python -m pip install numpy
$env:PYTHONPATH = "src"
python -m livetimbre
```

默认打开 `http://127.0.0.1:8731`。Edge 存在时用应用窗口，否则用系统浏览器。

| 参数 | 作用 |
| --- | --- |
| `--port 8731` | 端口。只绑本机回环地址 |
| `--no-browser` | 不弹窗口，适合自己开浏览器或写接口测试 |
| `--self-test` | 跑 `tests/` 里的单元测试后退出 |

关掉启动它的终端，采集和播放会一起停。

## 测试

```powershell
$env:PYTHONPATH = "src"
python -m unittest discover -s tests -v
```

`tests/test_processor.py` 用合成音检查音高、共振峰、噪声门和原声相似度，不打开麦克风。`tests/test_presets.py` 用临时目录检查 JSON 的夹取、覆盖和缺名字。

改 `src/livetimbre/processor.py` 或 `presets.py` 之后先跑这两处。设备打开不进单元测试，避免在没有麦的环境里失败。

## Rust 引擎

需要已安装的 Rust，以及带 C++ 工具的 Visual Studio Build Tools。`engine/third_party` 里是 Signalsmith Stretch 和 Signalsmith Linear 的头文件（MIT），由 `cc` 直接编译，不需要 LLVM。当前终端如果还看不到 `cargo`，先新开一个终端。

```powershell
cd C:\Users\User\livetimbre
$vcvars = "C:\Program Files (x86)\Microsoft Visual Studio\18\BuildTools\VC\Auxiliary\Build\vcvars64.bat"
cmd /c "call `"$vcvars`" && cargo test --manifest-path engine\Cargo.toml && cargo build --release --manifest-path engine\Cargo.toml"
```

产物是 `engine\target\release\livetimbre_dsp.dll`。重启 `python -m livetimbre` 后，`/api/state` 的 `dsp` 为 `rust`。

## 目录

```
engine/                  Rust 音高和共振峰，编译出 livetimbre_dsp.dll
src/livetimbre/
  __main__.py          命令行入口
  server.py            本机 HTTP，只服务页面和 /api
  engine.py            采集、处理线程、播放、监听
  winmm.py             Windows 波形设备
  processor.py         音高、共振峰、噪声门、均衡、短房间
  presets.py           音色 JSON 和 settings.json
  ui/index.html        整页界面，无构建步骤
  bundled_presets/     随仓库发布的示例音色
tests/
docs/
```

页面是单个 HTML 文件，改完刷新即可。Python 没有热重载，改 `.py` 要重启进程。

## 改哪里

| 想改的东西 | 文件 |
| --- | --- |
| 音高、共振峰算法 | `processor.py` 里的 `PhaseVocoder` |
| 噪声门、降噪、三段均衡、混响、压缩 | 同文件的 `NoiseGate`、`SpeechDenoiser`、`ToneEQ`、`SmallReverb`、`Compressor`。降噪本体在 `engine/` 里的 RNNoise |
| 块大小、采样率、FFT | `processor.py` 顶部常量。`BLOCK_SIZE` 必须是 `HOP` 的整数倍 |
| 滑块范围、字段名 | `presets.py` 的 `Timbre.clamp` / `to_dict` / `from_dict`，以及 `ui/index.html` 的 `<input>` |
| 示例音色 | `bundled_presets/*.json`。文件名排序决定列表顺序 |
| 设备枚举和缓冲块数 | `winmm.py`。输出设备 id 从 `10000` 起，避免和输入 id 撞车 |
| 接口路径 | `server.py`。页面里的 `fetch` 要一起改 |

用户音色在 `%APPDATA%\livetimbre\presets`，上次设备和上次音色在同目录的 `settings.json`。这两处不要提交进 git。

## 加一条处理时

`VoiceProcessor.process` 的顺序是：噪声门 → 降噪 → 相位声码器 → 低频、清晰度、高频 → 夸张 → 金属 → 混响 → 与延迟后的干声混合 → 压缩 → 峰值超过 0.98 时拉回。口播档把夸张目标收成 0，降噪至少 0.35，分析窗大约 80 ms。低延迟档用大约 40 ms 的窗，旋钮原样生效。整段 wav 走 `files.py` 的 `process_recording`，语速改变文件长度，不套直播的 200 ms 上限。

新效果插在声码器后面、混合前面，才能跟着「湿声」旋钮走。干声延迟必须等于声码器测出来的 `delay_samples`，否则混合时会梳状滤波。`VoiceProcessor` 启动时用一个冲激测这个延迟，然后 `reset()`。耳返音量在处理器之后、写出监听设备之前乘上，推流那一路不乘。

音高、共振峰、低频、清晰度、高频、夸张、湿声、房间、压缩、降噪每块往目标靠 45%，避免切音色时爆音。噪声门阈值立即生效。

## 约定

- 采样率固定 48000 Hz，单声道 `float32` 进入处理器。WASAPI 使用 32-bit float，播放端复制到各个声道。
- 界面和错误字符串用中文。代码标识用英文。
- 服务不要绑到 `0.0.0.0`。音频和音色文件都留在本机。
- 示例音色只放参数。录音、用户预设、声音模型不进仓库。

后续顺序和每条需求的技术选型写在 [需求对照和迭代计划](roadmap.md)。

## 这一版还没做

- 嘴到耳 100 ms 这条需求已取消；测量按钮还在，只用来看这台设备有多慢。口播档和低延迟档已经分开。每个音色可以另存一把全局热键。
- 自带并签名的虚拟声卡驱动。已经装好的虚拟声卡会被自动选为推流输出；驱动本身还没随安装包分发。
- 用自己的干声训练角色模型。模型库可以记下本机的 RVC 文件，实时声码器还在接入。参数音色继续可用。已有 wav 可以整段变声。视频变声已取消。
