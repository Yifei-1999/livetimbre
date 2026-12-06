# LiveTimbre

面向主播和自媒体的本地实时变声。麦克风进来之后，可以切成女声、男声、可爱、卡通、御姐、大叔、机器人或小猫，再送到你选的输出设备。OBS、直播伴侣选这块输出当麦克风即可。

音色是一份 JSON。拖动滑块就能听，满意后保存到本机，也可以导出文件换电脑。仓库里只有示例参数，没有任何人的录音。

开发文档在 [docs](docs/README.md)：[开发指南](docs/development.md)、[架构](docs/architecture.md)、[HTTP 接口](docs/http-api.md)、[音色文件](docs/timbre.md)。

## 这一版在做什么

直播用的是低延迟参数音色，目标是嘴到耳朵尽量留在几十毫秒里。角色模型（用自己的干声训练）留到后面，不放进这条实时链路。

界面打开后：

- 左边是角色音色：原声、女声、男声、可爱、卡通、御姐、大叔、机器人、小猫。数字键 `1`–`9` 在页面处于前台时切换。
- 中间调音高、共振峰和夸张。女声、男声要让音高和共振峰一起动；可爱和卡通再把夸张加上。
- 右边选麦克风、虚拟麦输出、耳机监听。监听和推流可以是两块声卡。

## 参考

结构上参考了这些公开项目，代码是这里自己写的：

- [w-okada/voice-changer](https://github.com/w-okada/voice-changer)（MIT）：本机实时变声的常用形态。本地服务加界面、可选直通、设备分开选、设置留在本机、音频按块处理。LiveTimbre 沿用这个形态，绑定在 `127.0.0.1`。
- [Signalsmith Stretch](https://github.com/Signalsmith-Audio/signalsmith-stretch)（MIT）：音高和共振峰分成两个旋钮。`engine/` 编译它的头文件，Python 在库存在时加载 `livetimbre_dsp.dll`。
- [RVC-Project/Retrieval-based-Voice-Conversion-WebUI](https://github.com/RVC-Project/Retrieval-based-Voice-Conversion-WebUI)：以后做「用自己的干声做角色音色」时再接。它适合录音和后期，不放进现在这条直播链路。

## 运行

需要 64 位 Windows 和 Python 3.11 或更新版本。音频走系统自带的波形接口，不另装声卡库。

```powershell
cd C:\Users\User\livetimbre
python -m pip install numpy
$env:PYTHONPATH = "src"
python -m livetimbre
```

浏览器会以应用窗口打开 `http://127.0.0.1:8731`。关掉终端即停止。

算法测试：

```powershell
$env:PYTHONPATH = "src"
python -m unittest discover -s tests -v
```

## 接到直播

1. 安装一块虚拟声卡，例如 [VB-Audio Virtual Cable](https://vb-audio.com/Cable/)。
2. LiveTimbre 的输出选 `CABLE Input`。
3. 耳机监听选你自己的耳机。
4. OBS 或直播伴侣的麦克风选 `CABLE Output`。

虚拟声卡驱动要签名，这一版不自带驱动，避免和系统音频驱动缠在一起。

## 音色文件

保存位置在 `%APPDATA%\livetimbre\presets`。示例：

```json
{
  "name": "我的口播",
  "pitchSemitones": -2.0,
  "formant": 0.85,
  "gateThresholdDb": -42,
  "presenceDb": 3,
  "mix": 1,
  "room": 0.05,
  "note": "连麦用"
}
```

`formant` 是倍率。`1` 不变，大于 1 共振峰上移，小于 1 下移。也可以写旧字段名 `formantShift`，读入时同样生效。

## 许可

MIT。见 [LICENSE](LICENSE)。
