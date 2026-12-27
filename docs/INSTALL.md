# 安装、启动与离线自检

[文档首页](README.md) · [第一次仿真](USAGE.md) · [命令行](CLI.md)

只想使用图形界面，下载对应系统的便携包即可，包内已带运行环境。要复现实验脚本、修改代码或检查计算路径，跳到[从源码运行](#从源码运行)。

## 选对下载包

先在[版本列表](https://github.com/baimo0001/RocketFlightSimulator/releases)确认已有 v4.0.0，再从 [4.0.0 发布页](https://github.com/baimo0001/RocketFlightSimulator/releases/tag/v4.0.0)下载一个 ZIP 和 [SHA256SUMS.txt](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.0.0/SHA256SUMS.txt)。在 Mac 的苹果菜单中打开“关于本机”，看芯片或处理器名称。

| 本机 | 下载 |
| --- | --- |
| Windows x64 | [Windows ZIP](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.0.0/RocketFlightSimulator-Windows-v4.0.0.zip) |
| Apple M 系列 | [Mac arm64 ZIP](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.0.0/RocketFlightSimulator-macOS-arm64-v4.0.0.zip) |
| Intel Mac | [Mac x86_64 ZIP](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.0.0/RocketFlightSimulator-macOS-x86_64-v4.0.0.zip) |

### 核对文件

在下载目录打开终端，计算原始 ZIP 的 SHA-256。Windows 可在 PowerShell 中使用 [Get-FileHash](https://learn.microsoft.com/zh-cn/powershell/module/microsoft.powershell.utility/get-filehash)。

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath .\RocketFlightSimulator-Windows-v4.0.0.zip
```

Mac 在“终端”中执行对应芯片的一行。

```sh
shasum -a 256 RocketFlightSimulator-macOS-arm64-v4.0.0.zip
shasum -a 256 RocketFlightSimulator-macOS-x86_64-v4.0.0.zip
```

与清单中**同名 ZIP** 的 64 位十六进制值逐字核对，字母大小写可忽略。若不一致，停止使用这份文件，从发布页重新下载。摘要一致只能说明与清单所列文件相符。

### 首次打开

- **Windows**　完整解压，进入 `RocketFlightSimulator` 目录并运行 `RocketFlightSimulator.exe`。程序未签名。请保留 `_internal`、`examples` 和 `docs` 等同级目录。需要桌面入口时可为程序创建快捷方式。
- **macOS**　解压后打开 `RocketFlightSimulator.app`。两个包均为临时签名，未经 Apple 公证，首次启动时可能受到 Gatekeeper 拦截。如遇拦截，请先核对来源和摘要，再参阅 [Apple 的 App 安全说明](https://support.apple.com/zh-cn/102445)。无法确认来源时请勿打开。

看到“火箭设计”“发动机与配置”“飞行仿真”三个工作区后，可以直接[运行启动演示](USAGE.md)。项目、报告和修改过的示例请保存到应用目录以外。

## 示例在哪里

Windows 程序旁边有 `examples`。在 Mac 的访达中，按住 Control 点按应用并选“显示包内容”，进入 `Contents/Resources/examples`，复制示例后再操作。也可以从[仓库示例目录](../examples/)取同名文件。下载单个 JSON 时用原始文件下载按钮，避免把网页存成 JSON。

| 文件 | 练习 |
| --- | --- |
| [山谷两级](../examples/山谷两级与六自由度.json) · [山谷三级](../examples/山谷三级与分段回收.json) · [脱离级余推](../examples/三级飞行与脱离级余推.json) | 打开[六自由度示例](releases/v4.0.0.md)，用三维回放核对分离、余推、开伞与地形接触。 |
| [上升定高侧面开伞](../examples/上升定高侧面开伞.json) · [起飞定时顶部开伞](../examples/起飞定时顶部开伞.json) · [双段分离回收](../examples/双段分离回收.json) | 在[分离回收页](SEPARATION.md)比较触发与各段轨迹。 |
| [首飞标定](../examples/首飞标定/) · [六面标定示例](../examples/传感器标定/六面示例.csv) | 用合成记录练习传感器校正和门限反算。 |
| [教学演示.json](../examples/教学演示.json) | 打开旧项目，复核事件时间。参数与启动演示有差别。 |
| [半椭圆双伞.json](../examples/半椭圆双伞.json) | 区分首伞和主伞触发事件。 |
| [抛物线收缩段.json](../examples/抛物线收缩段.json) | 核对变直径箭身与尾翼位置。 |
| [内弹道演示.json](../examples/内弹道演示.json) · [推力曲线示例.csv](../examples/推力曲线示例.csv) | 分别检查准稳态计算输入和外部曲线格式。 |
| [合成数据目录](../examples/end_to_end/README.md) | 连续完成推力导入、高度标定、散布和留一验证。 |

## 运行 100 例自检

自检使用随包的冻结工况，不上传项目。建议首次使用、换机器或排查跨平台差异时运行。保留报告以便复查。

**Windows**　在程序目录双击 `PlatformCheck.cmd`。等待检查完成，窗口末尾的 `Report` 给出临时 JSON 的位置。关闭窗口前可复制文件。

**macOS**　在包含应用的目录打开终端。下例把结果保存到个人目录，目标文件必须尚不存在。

```sh
./RocketFlightSimulator.app/Contents/MacOS/RocketFlightSimulator --platform-check --check-output "$HOME/rfs-check-310.json"
```

**检查结果**　退出码为 0，JSON 中 `count` 为 100、`passed` 为 `true`、`failures` 为空数组。100 个工况含 4 个预期截断。请按预期状态核对，不要求 100 个都落地。如果失败，先核对版本、架构和摘要，再保留异常索引及最大差值。公开[反馈](https://github.com/baimo0001/RocketFlightSimulator/issues/new?template=platform.yml)前移除个人路径。详见[自检口径](V2_DISTRIBUTION.md#在本机复算-100-组)。

## 从源码运行

下载[发布的源码包](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.0.0/RocketFlightSimulator-Source-v4.0.0.zip)或使用仓库检出的源码。在含 `app.py` 和 `requirements.txt` 的目录打开终端。下例使用 Python 3.12，图形界面还需要 Tk。

**Windows PowerShell**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

**macOS 终端**

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python app.py
```

后续教程用 `python` 表示这里的虚拟环境解释器。也可先在 PowerShell 运行 `.\.venv\Scripts\Activate.ps1`，或在 macOS 运行 `source .venv/bin/activate`。若系统限制脚本执行，直接用上面的解释器完整路径。

### 可选的编译扩展

普通源码运行可以使用 Python 路径。要复核编译版固定网格，在已装本机 C 编译器的环境中执行以下命令。

```sh
python -m pip install Cython==3.0.12 setuptools==75.8.0
python tools/build_native.py build_ext --inplace
python app.py --platform-check --check-output check-310.json
```

查看自检结果里的 `platform.extension`。值为 `true` 说明已加载扩展。某次计算实际用了哪个求解器，还需查看该次的 `solver_id`。构建环境与回归命令见[开发指南](DEVELOPMENT.md)。
