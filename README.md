# RocketFlightSimulator

RocketFlightSimulator 是一款可在 Windows 和 macOS 上离线运行的模型火箭仿真软件。输入箭体尺寸、质量和发动机推力曲线，查看从点火到落地的三维轨迹，比较风速、地形和开伞时刻对落点的影响。

**4.2.0 新增两项分析功能。** 用[飞控日志](#用飞控记录核对仿真)分别检查动力段和滑行段的偏差，或用[同批试车数据](#用同批试车数据估算峰高区间)估算峰高区间。默认物理模型沿用 4.1.0 的设置。

[第一次仿真](#第一次仿真) · [图文教程](docs/USAGE.md) · [用户手册](docs/README.md) · [验证结果](#运行速度与验证结果) · [版本说明](docs/releases/v4.2.0.md)

## 下载与启动

**[Windows x64](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.2.0/RocketFlightSimulator-Windows-v4.2.0.zip)** · **[Mac 版（Apple 芯片）](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.2.0/RocketFlightSimulator-macOS-arm64-v4.2.0.zip)** · **[Mac 版（Intel）](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.2.0/RocketFlightSimulator-macOS-x86_64-v4.2.0.zip)** · [4.2.0 全部文件](https://github.com/baimo0001/RocketFlightSimulator/releases/tag/v4.2.0)

<details>
<summary>选择版本、校验文件与首次启动</summary>

桌面版自带运行环境。下载对应的 ZIP 压缩包和 [SHA256SUMS.txt](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.2.0/SHA256SUMS.txt)，按[安装指南](docs/INSTALL.md#核对文件)核对校验值，再完整解压。

- **Windows** 在“设置 → 系统 → 关于”中查看系统类型。确认系统类型为 x64 后，打开解压目录中的 `RocketFlightSimulator.exe`，保留同目录下的 `_internal` 文件夹。
- **Mac** 在苹果菜单中打开“关于本机”。M 系列芯片选 Apple 芯片版，Intel 处理器选 Intel 版。解压后打开 `RocketFlightSimulator.app`。

Windows 版未签名。两个 Mac 版本均采用临时签名，尚未经过 Apple 公证。系统提示验证开发者身份时，请参阅[首次打开](docs/INSTALL.md#首次打开)。

</details>

[交互教程](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.2.0/RocketFlightSimulator-Tutorial-v4.2.0.html)可用浏览器直接打开，逐一查看 G69 的 11 次飞行记录。[离线手册](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.2.0/RocketFlightSimulator-Manual-v4.2.0.zip)解压后，从 `开始阅读.html` 进入。

![三级火箭在点火后 0.70 s 的三维回放。第一级已经分离，仍有 6.50 N 的推力。主箭由第二级发动机提供 10.80 N 的推力。](docs/images/tutorial-replay.png)

[在三维回放里看分离](#在三维回放里看分离)　图中第一级已脱离主箭，两台发动机仍在同时工作。拖动时间轴，查看分离、点火和燃尽的先后顺序。

<a name="快速开始"></a>

## 第一次仿真

**发动机燃尽后，火箭还会继续上升多久？** 用新建项目的默认参数运行一次仿真，从飞行事件表中找出答案。

1. 打开程序。如果正在编辑其他项目，先点击 **保存**，再点击 **新建**。
2. 点击 **运行仿真**。等窗口底部显示 **仿真完成 · 已落地**，打开 **飞行仿真 → 结果与曲线 → 飞行事件**。
3. 找到 **燃尽** 和 **最高点**。时间从点火开始计算。用最高点的时间和高度分别减去燃尽时的对应值。

| 飞行事件 | 点火后时间 | 高度 |
| --- | ---: | ---: |
| 燃尽 | 1.50 s | 66.37 m |
| 最高点 | 7.08 s | 246.14 m |
| 落地 | 56.82 s | 0.00 m |

燃尽时，火箭仍以约 77.17 m/s 的速度上升。此后，火箭继续上升了 **5.58 s**，高度增加了 **179.77 m**。在 **飞行曲线** 中，左上图的高度达到峰值时，右上图的竖直速度恰好降至零。

![无风飞行的高度、竖直速度、加速度和动压曲线。点火约 7.08 s 后，竖直速度由正转负，火箭从上升转入下降。](docs/images/tutorial-flight.png)

**保存和导出**　点击 **保存**，将项目命名为 `01-无风.json`。点击 **导出报告**，选好保存位置。在名称以 `火箭仿真报告_` 开头的文件夹中，打开 `report.html` 看曲线，打开 `events.csv` 查事件数据。

**只改一个参数**　进入 **飞行仿真 → 仿真条件 → 风廓线与可复现阵风**，将 **测风高度平均风速 / m/s** 改为 `3`，保留风向 0°（北风），再次运行。最高高度约为 **240.89 m**，落点在发射点以南约 **149.58 m**。[如何读懂落点坐标](docs/USAGE.md#练习二-加入北风)

> 如果仿真时长为 56.98 s，请核对项目来源。随软件提供的 `教学演示.json` 沿用早期的重力和开伞设置。上表采用 **新建** 项目的默认值。[两套参数的区别](docs/USAGE.md#常见问题)

<a name="410-飞控核对"></a>

## 用飞控记录核对仿真

飞控日志记录了飞行过程中的高度、角速度和加速度计读数。程序先对齐日志与仿真的时间轴，再分段比较。动力段看轴向比力的时间积分，滑行段用高度随时间的变化估算等效阻力面积。

### 从已知偏差读懂报告

1. 选择 **文件 → 仿真示例 → 飞控误差分解（合成）**，点击 **运行仿真**。
2. 等计算和模型比较结束，选择 **仿真 → 飞控日志核对…**，打开预选的 `合成偏差.csv`，再选择报告的保存位置。
3. 打开名称以 `飞控核对_` 开头的文件夹，在 `report.html` 中找到 **主段飞控核对 → 上升段误差分解**。

这组练习采用固定的起飞质量和燃烧时间。对照下表，查看程序从日志中估计出的偏差。

| 飞行阶段 | 生成日志时的设置 | 报告中的估计值 |
| --- | --- | --- |
| 动力段 | 总冲降低 20% | 等效总冲缺口 19.65% |
| 滑行段 | 阻力系数提高 25% | 等效阻力面积比仿真值高 26.26% |

总冲是推力对时间的积分。报告中的缺口同时受推力、质量和传感器偏差影响。要区分推力偏低与起飞质量偏大，先核对同批试车曲线、起飞前的称重记录和加速度计标定数据。分析滑行段时，还需结合风况和姿态。

[误差分解](docs/FLIGHT_LOG.md#420-上升段误差分解)适用于单级火箭近竖直、亚声速上升的飞行记录，要求到达最高点前没有分离或开伞事件。

分解结果保存在 `result.json` 的 `flight_log.diagnosis` 字段中。若峰顶附近相邻两帧的时间差超过采样间隔中位数的 10 倍，报告会提示数据缺失，并将实测峰高和峰时留空。

### 核对两套时钟

选择 **文件 → 仿真示例 → 六自由度飞控核对（合成）**，运行仿真后，按上面的步骤导入 `合成飞控.csv`。两套时钟相差 12 s。将各自的起飞时刻设为零后，程序在共同上升段对齐了 **347 帧**。示例给滚转角速度加了固定偏差，第一幅对照图显示的均方根误差（RMSE）约为 **0.02 rad/s**。

[逐帧核对示例](docs/FLIGHT_LOG.md) · [准备自己的飞控 CSV](docs/FLIGHT_LOG.md#数据格式) · [查找示例文件](docs/INSTALL.md#示例在哪里)

## 用同批试车数据估算峰高区间

打开 **六自由度飞控核对（合成）** 示例，选择 **仿真 → 试车批次与峰高区间…**，打开 `试车批次` 目录中的 [batch.json](examples/试车批次/batch.json)，再选择报告的保存位置。

示例将 3 条合成推力曲线与 2 个起飞质量值逐一配对。程序分别将等效喷流直径设为零和发动机壳体外径，每种设置对应 6 个工况。打开名称以 `试车批次_` 开头的文件夹，查看 `report.html` 中的平均推力曲线和峰高分布。

- 平均总冲约为 **23.675 N·s**。`mean_curve.csv` 保存平均推力曲线的全部采样点。
- 本例采用恒定阻力系数，两种喷流假设得到的峰高分位数相同。第 5、第 50 和第 95 百分位数依次为 **237.56 m、245.23 m、255.16 m**。

导入 HX711 数据时，需提供同批至少 3 次独立试车的 CSV 文件、每次试车前后的质量、试车温度、标定记录和实测起飞质量。当前测试使用合成数据，真实批次验收尚待开展。[试车清单格式与计算方法](docs/THRUST_BATCH.md)

<a name="六自由度与多级动力"></a>

## 在三维回放里看分离

选择 **文件 → 仿真示例 → 三级飞行与脱离级余推**，点击 **运行仿真**。在 **飞行仿真 → 结果与曲线** 中点击 **三维回放**，浏览器会打开本地回放页面。

在右侧 **飞行事件** 中点击 **第 2 级点火**，将时间轴拖到 **0.70 s**。主箭推力约为 **10.80 N**，第一级分离体的推力约为 **6.50 N**。第一级在 0.65 s 分离，第二级在 0.67 s 点火，第一级到 0.75 s 才燃尽。第一级分离后继续产生的推力就是余推。

[先看两级飞行](docs/USAGE.md#先看两级飞行) · [在两份 CSV 中核对余推](docs/USAGE.md#再看一级带着余推分离)

<a name="工作区"></a>

## 按任务查阅

| 任务 | 指南与示例 |
| --- | --- |
| 建立箭体模型 | [尺寸、质量与推力](docs/USAGE.md#建立自己的项目) · [常见构型](docs/CONFIGURATIONS.md) · [几何阻力](docs/AERODYNAMICS.md) |
| 导入已有设计 | [OpenRocket 项目](docs/ORK_IMPORT.md) · [旧项目迁移](docs/V2_MODELS.md) · [工作台与字号](docs/UI.md) |
| 比较风与地形的影响 | [用九个点定义坡地](docs/USAGE.md#练习三-让地面有坡度) · [比较山谷和平地](docs/USAGE.md#练习五-比较两套方案) · [100 次落点散布仿真](docs/MONTE_CARLO.md) |
| 设置开伞和回收 | [分段回收](docs/SEPARATION.md) · [侧面开伞](examples/上升定高侧面开伞.json) · [采样与滤波](examples/采样滤波与定高反算.json) · [时间补偿](examples/时间补偿与静压误差.json) |
| 设置多级动力 | [点火与分离](docs/releases/v4.0.0.md#串联动力) · [山谷两级](examples/山谷两级与六自由度.json) · [三级余推](examples/三级飞行与脱离级余推.json) · [山谷三级](examples/山谷三级与分段回收.json) |
| 用实测数据标定 | [首飞记录](docs/SEPARATION.md#导入最高点开伞的首飞记录) · [高度与阻力](docs/CALIBRATION.md) · [完整合成示例](examples/end_to_end/README.md) |
| 整理实飞记录 | [匿名数据卡](docs/FLIGHT_CARD.md) · [GPS 落点核对](examples/gps_validation/README.md) · [NDRT 双伞复算](docs/NDRT_RECOVERY.md) |
| 解释结果和提示 | [报告文件](docs/USAGE.md#从报告找数据) · [模型假设](docs/MODELS.md) · [三维飞行与回收](docs/THREE_DIMENSIONAL_FLIGHT.md) · [参数检查和风速扫描](docs/VALIDITY.md) |

从 4.0.0 升级时，注意六自由度模型的[高度基准](docs/releases/v4.1.0.md#六自由度高度迁移)。主段和分离体的 `altitude_m` 都以点火时整箭重心的位置为零点。`agl_m` 表示相对当地地面的高度。

<a name="如何理解精度"></a>

## 运行速度与验证结果

### 4.2.0 桌面验收

[第 66 批桌面验收](https://github.com/baimo0001/RocketFlightSimulator/actions/runs/53020236136)的 26 项任务全部通过。[七项发布条件](validation/release/v42/README.md)均已满足，[正式版附件核验](https://github.com/baimo0001/RocketFlightSimulator/actions/runs/53058495049)已完成。

下表给出并行负载下，桌面程序显示完整图表的响应时间。每个平台在同一台机器上交错测试两个版本，每版固定三轮。每轮用 20 个预热后的样本计算第 95 百分位数（P95），表中列出三轮 P95 的中位数。

| 平台 | 4.1.0 | 4.2.0 |
| --- | ---: | ---: |
| Windows x64 | 313.75 ms | 250.80 ms |
| Mac（Apple 芯片） | 307.85 ms | 225.62 ms |
| Mac（Intel） | 1,091.67 ms | 841.22 ms |

### 误差分解与实飞记录

- **[合成日志](validation/development/v42/science.json)**　48 组测试中，动力段等效总冲缺口的最大绝对误差为 0.989 个百分点，滑行段等效阻力面积的最大相对误差为 1.032%。12 组总冲保持原值的测试均无误报。
- **[G69 历史飞行](validation/development/v42/G69.md)**　11 次飞行中，默认模型给出的峰高均高于实测值。复核时，逐次调整推力曲线的幅值，使仿真与机载记录在起飞后的前 2 s 内的轴向比力积分相符，再用完整的六自由度模型复算。峰高绝对百分误差的中位数由 35.44% 降至 7.07%，其中一次仍高估 53.68%。这 11 次记录用于事后诊断。实飞预测精度的独立盲测尚未开展。
- **[与 RocketPy 对照](validation/development/v42/C1.md)**　8 个预先选定的单级算例共 64 项指标，全部符合预设限值。比较峰值攻角时，两款软件各取空速至少为 15 m/s 的上升段数据。若计入低速段，第 5 和第 8 个算例的峰值攻角差超过 2°。

**适用范围**　六自由度、地形和多级动力均为实验模型。马赫数达到 0.8 时，程序会提示超出模型适用范围。模型省略了科里奥利力。大攻角气动特性和姿态响应仍待独立实测验证。落点散布图展示给定输入下的模拟结果，实际场地评估还需结合现场测量和安全要求。

<details>
<summary>展开 4.1.0 的历史对照与原始记录</summary>

### 4.1.0 的历史对照

- **单次仿真耗时**　同一台 Apple M2 电脑上，两个版本各预热一次，交替计时各 9 次。单级平地六自由度仿真的耗时中位数从 4.0.0 的 235.24 ms 降至 4.1.0 的 90.98 ms，缩短 61.3%。计时涵盖建模、积分和采样，启动、绘图和导出另计。[计时条件](docs/releases/v4.1.0.md#运行效率) · [三平台图表响应时间](docs/V41_CHARTS.md#410-正式版的图表响应时间) · [4.0.0 对照基线](docs/releases/v4.0.0.md#单次仿真耗时)
- **桌面验收**　[第 63 批验收](https://github.com/baimo0001/RocketFlightSimulator/actions/runs/52716666746)的 26 项任务全部通过。Windows x64、Apple 芯片 Mac 和 Intel Mac 各完成 14,000 个传统构型和 1,000 个扩展工程的计算，另用独立求解器复算其中 100 个扩展工程。各平台的程序包均完成两轮自检，每轮 100 例，两轮结果一致。
- **跨软件对照**　以两个合成构型对照 OpenRocket 和 RocketPy。31 项指标中 27 项达标，3 项峰值攻角差和 1 项水平落点差超出限值。[逐项结果与原因分析](validation/development/v41/external/README.md)
- **实飞对照**　[27 次 Raven 气压记录](validation/development/v41/public/review/README.md)中，以发动机壳体外径代替未知喷流直径时，峰高绝对百分误差的中位数为 12.59%。改用默认值 0 时，中位数为 13.39%。两种设置下各有 13 次误差在 10% 以内。其他数据见[两次六轴飞控记录](validation/development/v41/teensy/README.md)、[Green Eggs 飞行](validation/development/v41/green_eggs/README.md)与[早期 12 份记录](docs/V31_VALIDATION.md#公开飞行复算)。
- **科创论坛资料**　从 112 个主题中整理出 [121 次飞行](validation/development/v41/kechuang/README.md)。其中 12 次的主要观测值有仪器数据或丈量依据，另 109 次来自作者报告、音视频计时或估算。这批资料用于查阅飞行现象。实飞误差另用具备完整飞前输入的记录统计。

</details>

<a name="310-批量散布与实飞核对"></a>
<a name="320-上升段开伞与分离回收"></a>

[上升段开伞与分离回收](docs/SEPARATION.md) · [批量散布与实飞核对](docs/V31_VALIDATION.md) · [固定网格数值对照](docs/V31_RELEASE_CRITERIA.md) · [验证资料索引](docs/RESEARCH.md) · [历次桌面验收](https://github.com/baimo0001/RocketFlightSimulator/actions/workflows/release.yml)

## 从源码运行

下载 [4.2.0 源码包](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.2.0/RocketFlightSimulator-Source-v4.2.0.zip)，按[源码安装指南](docs/INSTALL.md#从源码运行)准备 Python 3.12、Tk 和项目依赖。激活虚拟环境后，在包含 `app.py` 的目录中运行以下命令，打开桌面程序。

```sh
python app.py
```

也可以直接在命令行复现上面的无风飞行。选择一个新的输出目录，计算结束后打开 `outputs/first-flight/report.html`。

```sh
python app.py --demo --preset fast --run --export outputs/first-flight
```

标准 B 档六自由度仿真在编译扩展可用且满足计算条件时自动调用扩展，其余情况使用 Python。结果中的 `calc_path` 记录各段实际使用的计算路径。

[命令行示例](docs/CLI.md#两种演示输入) · [开发指南](docs/DEVELOPMENT.md) · [程序架构](docs/ARCHITECTURE.md) · [更新记录](CHANGELOG.md) · [历次版本](docs/releases/README.md) · [最新稳定版](https://github.com/baimo0001/RocketFlightSimulator/releases/latest)

<a name="300-批量计算与自检"></a>
<a name="20-的主要变化"></a>

[3.0 批量计算与自检](docs/releases/README.md#300-批量计算与自检) · [2.0 与 1.6 对照](docs/releases/README.md#200-与-160-的对照)

## 许可

原创代码和公开的合成示例采用 [MIT 许可证](LICENSE)。依赖、资料和图形资源的使用条件见[第三方说明](THIRD_PARTY_NOTICES.md)。
