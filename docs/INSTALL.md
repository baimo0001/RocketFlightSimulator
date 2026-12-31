# 安装、启动与离线自检

[手册首页](README.md) · [第一次仿真](USAGE.md) · [找到示例](#示例在哪里) · [从源码运行](#从源码运行)

[4.2.0 桌面版](releases/v4.2.0.md)已包含 Python 和运行所需的组件。第一次使用，先下载程序压缩包和校验清单，核对后解压打开。想直接看飞行曲线，可以跳过文末的自检和源码安装。

[交互教程 HTML](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.2.0/RocketFlightSimulator-Tutorial-v4.2.0.html) · [离线手册 ZIP](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.2.0/RocketFlightSimulator-Manual-v4.2.0.zip)。教程可用浏览器直接打开。手册解压后打开 `开始阅读.html`。两份资料与程序包使用同一份校验清单。

## 选对下载包

打开 [4.2.0 发布页](https://github.com/baimo0001/RocketFlightSimulator/releases/tag/v4.2.0)，展开 **Assets**（下载文件），也可以直接点下表中的链接。只选一份与电脑匹配的 ZIP 压缩包，再下载 [SHA256SUMS.txt](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.2.0/SHA256SUMS.txt) 这份文件校验清单。把两个文件放在同一个文件夹里，例如“下载”。

| 先看电脑信息 | 下载对应的压缩包 |
| --- | --- |
| Windows，在 **设置 → 系统** 中打开 **系统信息** 或 **关于**，查看“系统类型”，处理器为 x64 | [RocketFlightSimulator-Windows-v4.2.0.zip](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.2.0/RocketFlightSimulator-Windows-v4.2.0.zip) |
| Mac，苹果菜单中的 **关于本机** 显示“芯片”为 Apple M 系列 | [RocketFlightSimulator-macOS-arm64-v4.2.0.zip](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.2.0/RocketFlightSimulator-macOS-arm64-v4.2.0.zip) |
| Mac，**关于本机** 显示“处理器”为 Intel | [RocketFlightSimulator-macOS-x86_64-v4.2.0.zip](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.2.0/RocketFlightSimulator-macOS-x86_64-v4.2.0.zip) |

名称里有 `Source` 或 `Source code` 的文件是程序源代码。如果解压后只看到 `app.py`、`requirements.txt` 和很多文件夹，请回到上表下载桌面包。

### 核对文件

SHA-256 是根据文件内容算出的校验值。先留着原始下载文件，打开下载的 `SHA256SUMS.txt`，找到与你下载的文件**名称完全相同**的那一行。下面两种方法按系统选一种。

**Windows**

1. 在文件资源管理器中打开 ZIP 所在的文件夹。点上方地址栏，输入 `powershell`，按回车。
2. 复制下一行到窗口中，按回车。窗口会显示一串校验值。命令原理见 [Microsoft 的 Get-FileHash 说明](https://learn.microsoft.com/zh-cn/powershell/module/microsoft.powershell.utility/get-filehash)。

```powershell
(Get-FileHash -Algorithm SHA256 -LiteralPath .\RocketFlightSimulator-Windows-v4.2.0.zip).Hash
```

**Mac**

1. 按 Command + 空格，搜索并打开“终端”。
2. 输入 `shasum -a 256`，再按一次空格。把访达里的 ZIP 拖到终端窗口，系统会补上路径。按回车。
3. 如果压缩包保存在默认的“下载”文件夹，也可以直接执行下面与芯片对应的一行。

```sh
shasum -a 256 "$HOME/Downloads/RocketFlightSimulator-macOS-arm64-v4.2.0.zip"
shasum -a 256 "$HOME/Downloads/RocketFlightSimulator-macOS-x86_64-v4.2.0.zip"
```

用输出的 64 个十六进制字符与清单中的同名文件逐字核对，英文字母大小写可以忽略。两者相同说明下载内容与清单一致。若有差异，先确认系统、版本和文件名，再从原发布页重新下载。若浏览器下载后自动解压，请保留原始下载文件，使用它来核对。

### 首次打开

**Windows**

1. 右键点击 ZIP，选 **全部解压缩**，选择目标文件夹并等待解压结束。请从解压后的文件夹启动程序。
2. 打开解压得到的 `RocketFlightSimulator` 文件夹。确认里面有 `RocketFlightSimulator.exe`、`_internal`、`examples` 和 `docs`。如果系统隐藏扩展名，可以看文件类型，主程序的类型是“应用程序”。
3. 双击 `RocketFlightSimulator.exe`。若想从桌面启动，给它创建快捷方式。移动软件时请移动整个文件夹。Windows 版未签名，遇到系统警告时请先核实来源和文件校验值。

**Mac**

1. 在访达中双击 ZIP，得到 `RocketFlightSimulator.app`。访达可能只显示 `RocketFlightSimulator`。可把它拖入“应用程序”文件夹。
2. 双击打开。两个 Mac 包均采用临时签名，未经 Apple 公证。若系统拦截启动，先核实下载来源和校验值，再按 [Apple 的 App 安全说明](https://support.apple.com/zh-cn/102445)处理。若系统提示软件有害或来源存疑，请停止打开。

**怎样确认打开成功？** 主窗口会显示 **火箭设计**、**发动机与配置**、**飞行仿真**。新建一个自己的练习文件夹保存项目和报告，再按[第一课](USAGE.md#练习一-模拟一次无风飞行)运行默认项目。以后更新程序，保留这个练习文件夹即可。

## 示例在哪里

**从菜单载入。** 打开程序的 **文件 → 仿真示例**。选 **山谷两级与六自由度**，程序就会载入一份副本。点 **运行仿真**，再点 **三维回放**。要编辑示例，点 **保存** 并给副本起个新名字。

**直接查找文件。** 菜单只列出部分示例。要打开其他文件，请到下面的位置查找。把需要的文件复制到自己的练习文件夹。项目 JSON 用主窗口的 **打开** 读取，散布配置 JSON 用 **落点散布 → 载入配置** 读取。

- Windows 进入 `RocketFlightSimulator.exe` 旁的 `examples` 文件夹。
- Mac 在访达中按住 Control 键点按应用，选 **显示包内容**，依次打开 `Contents → Resources → examples`。
- 在线浏览[仓库示例目录](../examples/)时，点开对应文件，使用下载原始文件的按钮。若存下来的文件扩展名是 `.html`，请重新下载原始数据。

| 文件 | 练习 |
| --- | --- |
| [坡地.csv](../examples/坡地.csv) | 按[地形练习](USAGE.md#导入地形)选择 **导入地形…**，观察相对高度与离地高度的区别。 |
| [六自由度单级.json](../examples/飞控核对/六自由度单级.json) · [合成飞控.csv](../examples/飞控核对/合成飞控.csv) | 先打开 JSON 项目并运行，再从 **仿真 → 飞控日志核对…** 读取 CSV。[按步骤核对](FLIGHT_LOG.md) |
| [山谷两级](../examples/山谷两级与六自由度.json) · [山谷三级](../examples/山谷三级与分段回收.json) · [脱离级余推](../examples/三级飞行与脱离级余推.json) | 按[三维回放练习](USAGE.md#练习四-在三维回放里追踪第一级)操作，用三维回放核对分离、余推、开伞与地形接触。 |
| [上升定高侧面开伞](../examples/上升定高侧面开伞.json) · [起飞定时顶部开伞](../examples/起飞定时顶部开伞.json) · [双段分离回收](../examples/双段分离回收.json) | 在[分离回收页](SEPARATION.md)比较触发与各段轨迹。 |
| [首飞标定](../examples/首飞标定/) · [六面标定示例](../examples/传感器标定/六面示例.csv) | 用合成记录练习传感器校正和门限反算。 |
| [教学演示.json](../examples/教学演示.json) | 旧版演示的落地时间约为 56.98 s。第一课点 **新建**，落地时间约为 56.82 s。 |
| [半椭圆双伞.json](../examples/半椭圆双伞.json) | 区分首伞和主伞触发事件。 |
| [抛物线收缩段.json](../examples/抛物线收缩段.json) | 核对变直径箭身与尾翼位置。 |
| [内弹道演示.json](../examples/内弹道演示.json) · [推力曲线示例.csv](../examples/推力曲线示例.csv) | 分别检查准稳态计算输入和外部曲线格式。 |
| [合成数据目录](../examples/end_to_end/README.md) | 连续完成推力导入、高度标定、散布和留一验证。 |

## 运行 100 例自检

自检使用随包的冻结工况，不上传项目。建议首次使用、换机器或排查跨平台差异时运行。保留报告以便复查。

**Windows** 在程序目录双击 `PlatformCheck.cmd`。等待检查完成，窗口末尾的 `Report` 给出临时 JSON 的位置。关闭窗口前可复制文件。

**macOS** 打开“终端”，输入 `cd` 和一个空格，再把包含应用的文件夹拖到终端中，按回车。下例把结果保存到个人目录，目标文件必须尚不存在。

```sh
./RocketFlightSimulator.app/Contents/MacOS/RocketFlightSimulator --platform-check --check-output "$HOME/rfs-check-410.json"
```

用文本编辑器打开生成的 JSON 文件，查看自检结果。自检成功时，程序退出码为 0，文件中 `count` 为 100、`passed` 为 `true`、`failures` 为空数组。100 个工况中，有 4 个按设计提前截断。它们的预期结果为“截断”，也计入通过数。如果失败，先核对版本、处理器架构和 ZIP 校验值，再保留异常索引及最大差值。公开[反馈](https://github.com/baimo0001/RocketFlightSimulator/issues/new?template=platform.yml)前移除个人路径。详见[自检口径](V2_DISTRIBUTION.md#在本机复算-100-组)。

## 从源码运行

下载[发布的源码包](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.2.0/RocketFlightSimulator-Source-v4.2.0.zip)或使用仓库检出的源码。在含 `app.py` 和 `requirements.txt` 的目录打开终端。下例使用 Python 3.12，图形界面还需要 Tk。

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

直接从源码运行时，可以使用纯 Python 实现。要复核编译版固定网格，在已装本机 C 编译器的环境中执行以下命令。

```sh
python -m pip install Cython==3.0.12 setuptools==75.8.0
python tools/build_native.py build_ext --inplace
python app.py --platform-check --check-output check-410.json
```

查看自检结果里的 `platform.extension`。值为 `true` 说明已加载扩展。某次计算实际用了哪个求解器，还需查看该次的 `solver_id`。构建环境与回归命令见[开发指南](DEVELOPMENT.md)。
