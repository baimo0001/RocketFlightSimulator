# RocketFlightSimulator

RocketFlightSimulator 是一款离线模型火箭仿真软件。打开内置项目，点 **运行仿真**，就能看到火箭何时离开导轨、升到多高、何时开伞、最后落在哪里。还可以导入自己的尺寸、推力曲线和地形，比较不同方案。

**4.1.0rc1 是候选版。** 下方提供候选包，主要用于核对分离高度、原生计算和飞控导入。日常使用可继续选择 [4.0.0 稳定版](https://github.com/baimo0001/RocketFlightSimulator/releases/tag/v4.0.0)。

**[下载 4.1.0rc1](https://github.com/baimo0001/RocketFlightSimulator/releases/tag/v4.1.0rc1)** · [安装指南](docs/INSTALL.md) · [零基础教程](docs/USAGE.md) · [手册目录](docs/README.md) · [4.1.0rc1 版本说明](docs/releases/v4.1.0rc1.md)

## 下载与启动

桌面包自带运行环境。按下表下载一个 ZIP 即可。Mac 用户可在苹果菜单的 **关于本机** 里查看芯片或处理器名称。

| 系统 | 4.1.0rc1 便携包 |
| --- | --- |
| Windows x64 | [Windows x64](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.1.0rc1/RocketFlightSimulator-Windows-v4.1.0rc1.zip) |
| Mac 搭载 Apple 芯片 | [macOS arm64](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.1.0rc1/RocketFlightSimulator-macOS-arm64-v4.1.0rc1.zip) |
| Mac 搭载 Intel 处理器 | [macOS x86_64](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.1.0rc1/RocketFlightSimulator-macOS-x86_64-v4.1.0rc1.zip) |

1. 从同一发布页下载 [SHA256SUMS.txt](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.1.0rc1/SHA256SUMS.txt)，按[文件核对步骤](docs/INSTALL.md#核对文件)检查下载的 ZIP。Windows 程序未签名，两个 Mac 包采用临时签名，未经 Apple 公证。
2. Windows 用户请完整解压，保留 `_internal` 等同级文件夹，双击 `RocketFlightSimulator.exe`。Mac 用户解压后双击 `RocketFlightSimulator.app`。遇到系统提示时，请看[首次打开](docs/INSTALL.md#首次打开)。
3. 看到 **火箭设计**、**发动机与配置** 和 **飞行仿真** 三个工作区，就可以开始练习了。

<a name="快速开始"></a>

## 第一次仿真

1. 保留启动参数，点击 **运行仿真**。如果刚编辑过别的项目，先保存，再点 **新建**。
2. 在 **飞行仿真 → 结果与曲线 → 飞行事件** 找到“燃尽”和“最高点”。发动机在 1.50 秒时燃尽，火箭继续上升，约在 7.08 秒达到 246.14 米，约在 56.82 秒落地。
3. 点 **保存**，把可编辑的项目存为 JSON 文件。再点 **导出报告**，选择一个文件夹，打开新生成的报告子文件夹。双击 `report.html` 看图，打开 `events.csv` 查事件时间。

![启动演示的飞行曲线。左上图为高度，右上图为竖直速度。](docs/images/tutorial-flight.png)

**接下来只改一个数。** 把风速从 0 改为 3 m/s，风向保留北风。落地点会移到发射点的哪一边？[跟着教程复算并读出坐标](docs/USAGE.md#练习二-只改一项风速)。

## 4.1.0rc1 飞控核对

打开 **文件 → 仿真示例 → 六自由度飞控核对（合成）**，运行后选 **仿真 → 飞控日志核对…**。使用随包 CSV 导出报告，可以检查角速度和比力曲线。自己的日志需先按[飞控数据格式](docs/FLIGHT_LOG.md)确认单位和机体轴方向。

- 六自由度主段与分离体的高度统一从点火时整箭重心算起。读旧数据前请看[高度换算](docs/releases/v4.1.0.md)。
- 标准 B 档六自由度可用原生加速。各段的 `calc_path` 标记实际计算路径。遇到不支持加速的输入时，程序改用 Python。
- 峰顶附近出现超过中位采样间隔 10 倍的空隙时，实测峰高、峰时及对应误差留空。导出飞控核对报告时请选择新目录或空目录。
- [实测与限制](docs/releases/v4.1.0rc1.md)列出计时条件、实飞误差和超出跨软件对照限值的 4 个指标。六自由度、地形和多级动力仍属实验模型。

## 六自由度与多级动力

打开 **文件 → 仿真示例**，选下表中的项目，运行后点 **三维回放**。六自由度模型会同时计算箭体的位置和姿态。分离后，点击不同部件的图例就能追踪它们各自的运动。

| 示例 | 在哪里看 | 观察重点 |
| --- | --- | --- |
| [山谷两级与六自由度](examples/山谷两级与六自由度.json) | [两级飞行回放](docs/USAGE.md#先看两级飞行) | 一级先燃尽再分离。一级落地后，主段继续飞行。 |
| [三级飞行与脱离级余推](examples/三级飞行与脱离级余推.json) | [暂停在 0.70 秒附近](docs/USAGE.md#再看一级带着余推分离) | 一级已经脱离，二级已经点火，两段同时有推力。 |
| [山谷三级与分段回收](examples/山谷三级与分段回收.json) | [比较山谷和平地](docs/USAGE.md#练习五-比较两套方案) | 五条轨迹各自结束。逐次比较同一组输入下的主段落点。 |

想自己导入地形，可以先用[九个点画一块坡地](docs/USAGE.md#练习三-让地面有坡度)。要编辑各级的点火、分离和回收设置，打开 **仿真 → 六自由度、地形与多级动力**，参照[参数和事件说明](docs/releases/v4.0.0.md#串联动力)。

![设计工作台。左侧选择部件，右侧编辑参数，下方查看箭体、重心和压心。](docs/images/workspace-current.png)

<a name="工作区"></a>

## 按任务查阅

| 任务 | 从这里开始 |
| --- | --- |
| 模拟上升段开伞 | [侧面、顶部与双段分离回收](docs/SEPARATION.md) · [侧面示例](examples/上升定高侧面开伞.json) · [采样滤波与定高反算](examples/采样滤波与定高反算.json) · [时间补偿与静压误差](examples/时间补偿与静压误差.json) |
| 建一个自己的项目 | [输入顺序与单位](docs/USAGE.md) · [支持的构型](docs/CONFIGURATIONS.md) · [几何阻力](docs/AERODYNAMICS.md) |
| 用已有文件复算 | [旧项目迁移](docs/V2_MODELS.md) · [导入 OpenRocket](docs/ORK_IMPORT.md) · [界面与字号](docs/UI.md) |
| 读懂结果和提示 | [模型与适用条件](docs/MODELS.md) · [三维飞行与回收](docs/THREE_DIMENSIONAL_FLIGHT.md) · [参数检查和风速扫描](docs/VALIDITY.md) |
| 用首飞气压和加速度标定 | [操作说明与 CSV 格式](docs/SEPARATION.md#导入最高点开伞的首飞记录) |
| 用高度记录标定阻力 | [完整合成示例](examples/end_to_end/README.md) · [标定与留一验证](docs/CALIBRATION.md) |
| 核对实飞记录 | [飞控 CSV](docs/FLIGHT_LOG.md) · [匿名数据卡](docs/FLIGHT_CARD.md) · [GPS 落点核对](examples/gps_validation/README.md) · [NDRT 双伞复算](docs/NDRT_RECOVERY.md) |
| 复核或参与开发 | [验证资料索引](docs/RESEARCH.md) · [开发指南](docs/DEVELOPMENT.md) · [架构](docs/ARCHITECTURE.md) · [更新记录](CHANGELOG.md) · [历次版本](docs/releases/README.md) |

## 如何理解精度

- **旧版数值对照**　4.0.0 在 Windows x64、Apple 芯片 Mac 和 Intel Mac 上分别通过了 14,000 个传统构型的对照测试。每个平台另完成 1,000 个扩展工况、100 例加严复算和两轮各 100 例安装包自检。详见[验收方法和耗时](docs/releases/v4.0.0.md#单次仿真耗时)。
- **跨软件对照**　4.1 开发阶段以两个合成构型对照 OpenRocket 和 RocketPy，31 项中 27 项通过，整体未通过。详见[预设限值与超限原因](validation/development/v41/external/README.md)。
- **实飞对照**　[27 次公开气压记录](validation/development/v41/public/review/README.md)的峰高绝对百分误差中位数为 12.59%。[两次六轴飞控记录](validation/development/v41/teensy/README.md)和[早期 12 份公开记录](docs/V31_VALIDATION.md#公开飞行复算)分别报告。各组构型、仪器和输入条件不同，不能从组间差异推算版本改进幅度。
- **适用范围**　六自由度、地形和多级动力仍属实验模型。当前计算省略科氏力，大攻角下的气动精度仍需实测。散布图用于比较仿真结果，实际场地条件须结合现场测量与安全评估确认。

<a name="310-批量散布与实飞核对"></a>
<a name="320-上升段开伞与分离回收"></a>

早期功能可查[上升段开伞与分离回收](docs/SEPARATION.md)、[批量散布与实飞核对](docs/V31_VALIDATION.md)、[固定网格数值对照](docs/V31_RELEASE_CRITERIA.md)和[各版更新记录](CHANGELOG.md)。

<a name="从源码运行"></a>

## 从源码运行

使用 Python 3.12 和 Tk，按[源码安装步骤](docs/INSTALL.md#从源码运行)创建环境。激活环境后，在项目根目录执行 `python app.py`。要复现上面的启动演示，也可以[直接导出报告](docs/CLI.md#两种演示输入)。

<a name="300-批量计算与自检"></a>
<a name="20-的主要变化"></a>

[最新稳定版](https://github.com/baimo0001/RocketFlightSimulator/releases/latest) · [3.0 批量计算与自检](docs/releases/README.md#300-批量计算与自检) · [2.0 与 1.6 对照](docs/releases/README.md#200-与-160-的对照)

## 许可

原创代码与公开合成示例采用 [MIT 许可证](LICENSE)。依赖、资料和图形资源的使用条件见[第三方说明](THIRD_PARTY_NOTICES.md)。
