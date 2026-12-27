# RocketFlightSimulator

> **4.0.0 · 六自由度、复杂地形与多级动力**　[模型说明和验收门槛](docs/releases/v4.0.0.md) · [山谷两级示例](examples/山谷两级与六自由度.json) · [山谷三级示例](examples/山谷三级与分段回收.json) · [脱离级余推示例](examples/三级飞行与脱离级余推.json)

RocketFlightSimulator 是一款模型火箭仿真软件。输入箭体尺寸、质量和推力曲线，就能查看从离轨到落地的飞行过程、估计落点分布，并用实飞记录标定阻力。

**[下载 4.0.0](https://github.com/baimo0001/RocketFlightSimulator/releases/tag/v4.0.0)** · [第一次仿真](docs/USAGE.md) · [全部文档](docs/README.md) · [命令行](docs/CLI.md)

![macOS 设计工作台。左侧为组件树，右侧选择火箭部件，下方侧视图标出重心和压心。](docs/images/workspace-current.png)

<a name="快速开始"></a>

## 下载与启动

下表链接在 4.0.0 正式发布时生效。可在[全部版本](https://github.com/baimo0001/RocketFlightSimulator/releases)确认当前公开版本。

| 系统 | 4.0.0 便携包 |
| --- | --- |
| Windows 64 位 | [Windows x64](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.0.0/RocketFlightSimulator-Windows-v4.0.0.zip) |
| Mac 搭载 Apple 芯片 | [macOS arm64](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.0.0/RocketFlightSimulator-macOS-arm64-v4.0.0.zip) |
| Mac 搭载 Intel 处理器 | [macOS x86_64](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.0.0/RocketFlightSimulator-macOS-x86_64-v4.0.0.zip) |

完整解压后，Windows 运行 `RocketFlightSimulator.exe`，保留同目录的 `_internal`。Mac 打开 `RocketFlightSimulator.app`。

Windows 包未签名。两个 Mac 包采用临时签名，未经 Apple 公证，首次启动时可能受到 Gatekeeper 拦截。打开前请核对 [SHA-256](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.0.0/SHA256SUMS.txt)。遇到系统提示或想从源码运行，见[安装与自检](docs/INSTALL.md)。

## 第一次仿真

1. 打开应用，保留启动时的演示参数，点击 **运行仿真**。
2. 在 **飞行仿真 → 结果与曲线** 查看高度曲线。演示项目约在 7.08 s 到达最高点 246.14 m，约在 56.82 s 落地。
3. 点击 **保存**，把可编辑项目另存为 JSON。点击 **导出报告**，在新建的报告子目录打开 `report.html`。逐项核对事件可查看 `events.csv`。

**想试试有风的情况？** 打开 **落点散布**，先运行 100 次。查看数值落地数、范围内落点数和全部落点分布，再读椭圆。见[散布练习与图例](docs/MONTE_CARLO.md)。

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
| 核对实飞记录 | [匿名数据卡](docs/FLIGHT_CARD.md) · [GPS 落点核对](examples/gps_validation/README.md) · [NDRT 双伞复算](docs/NDRT_RECOVERY.md) |
| 复核或参与开发 | [验证资料索引](docs/RESEARCH.md) · [开发指南](docs/DEVELOPMENT.md) · [架构](docs/ARCHITECTURE.md) · [更新记录](CHANGELOG.md) · [历次版本](docs/releases/README.md) |

## 4.0.0 六自由度与多级动力

选择 **文件 → 仿真示例 → 山谷三级与分段回收**，运行后打开 **三维回放**。按事件跳转，依次聚焦主段、两个助推级、独立上段和滑翔载荷。每一段都可查看自己的姿态、轨迹和落点。打开 [三级飞行与脱离级余推](examples/三级飞行与脱离级余推.json)，将时间轴拖到 0.70 秒，可查看已脱离的一级和主箭各自的推力与剩余推进剂。

- 通过 **仿真 → 六自由度、地形与多级动力** 调整各级点火与分离时序，导入米制地形，设置分离后的姿态参数。提前分离时，未消耗的推进剂跟随脱离级继续燃烧。
- 打开导出目录中的 `report.html`，用 `stage_history.csv` 核对连接期间和脱离后的冲量，用 `separation_checks.csv` 核对分离瞬间的质量、质心和动量残差。
- 在 **仿真 → 多方案对比** 中用相同的抽样输入比较山谷与平地。散布报告同时列出各段落点与同一次试验的联合命中情况。

## 3.2.0 上升段开伞与分离回收

在 4.0.0 的 **文件 → 仿真示例** 打开一个回收项目，运行后查看 **结果与曲线 → 回收轨迹**。在 **飞行仿真 → 分离回收** 可填写自己的质量、推力曲线与伞参数。

- **比较开伞方式。** 支持侧面开伞、顶部系留和上下两段独立回收，可另加滑翔机。双段最高点自动取两箭段的较大值。
- **从目标最高点反算。** 首伞可按上升高度或起飞后时间触发，可设定时兜底。反算考虑采样、滤波和机构延迟，可联合标定时间补偿。
- **用首飞数据校正。** 导入气压和加速度记录，预览静压系数、等效推力和延迟。可按器件开启加速度计误差，支持发射台清零和[六面标定](docs/SEPARATION.md#导入六面标定数据)。

[3.2.0 版本说明](docs/releases/v3.2.0.md) · [回收示例与适用范围](docs/SEPARATION.md) · [首飞标定示例](examples/首飞标定/)

<a name="310-批量散布与实飞核对"></a>

## 3.1.0 批量散布与实飞核对

- **批量散布默认使用固定网格。** 桌面新建项目的单次仿真仍用快速 LSODA，已有项目保留保存的档位。固定网格适用于编译版内置标准 B 模型。复查旧散布时可指定 `fast`，或选 `project` 跟随单次设置。
- **批量计算用时缩短。** 三个平台各做 9 组交替计时，每批 1,000 次、4 个进程。与快速档相比，从提交到绘图和导出完成，默认阵风项目的加速中位数为 5.60–6.26 倍，NDRT 双伞为 2.31–2.51 倍。两组均无回退。频繁回退时可能更慢。[逐平台计时与 95% 区间](docs/V31_VALIDATION.md#310-三平台计时)
- **修复慢机丢失预览。** 完整图表先到时直接显示完整结果。使用 3 或 4 个逻辑处理器的 Windows 设备在自动并行模式下会给编辑任务短暂让出计算资源。[版本说明](docs/releases/v3.1.0.md)

## 如何理解精度

3.1.0 在三个平台对 14,000 个不同构型做了[数值对照](docs/V31_RELEASE_CRITERIA.md)。固定网格与自适应 DOP853 的最大水平落点差为 0.04459 mm。这项检查衡量两种数值算法的差异，不覆盖 3.2.0 新增的分离与传感器模型。

**落点精度未经独立实飞验证。** 12 份公开记录复算的最高点绝对相对误差中位数为 5.87%。最高点误差不能换算成落点误差。4.0.0 的滚转、地形和多级动力属于实验模型，未计入科氏力。大攻角下的气动精度仍待验证。散布图和场地规则不能单独作为放飞依据。

<a name="从源码运行"></a>

## 从源码运行

使用 Python 3.12 和 Tk，按[源码安装步骤](docs/INSTALL.md#从源码运行)创建环境。激活环境后，在项目根目录执行 `python app.py`。要复现上面的启动演示，也可以[直接导出报告](docs/CLI.md#两种演示输入)。

<a name="300-批量计算与自检"></a>
<a name="20-的主要变化"></a>

[最新稳定版](https://github.com/baimo0001/RocketFlightSimulator/releases/latest) · [3.0 批量计算与自检](docs/releases/README.md#300-批量计算与自检) · [2.0 与 1.6 对照](docs/releases/README.md#200-与-160-的对照)

## 许可

原创代码与公开合成示例采用 [MIT 许可证](LICENSE)。依赖、资料和图形资源的使用条件见[第三方说明](THIRD_PARTY_NOTICES.md)。
