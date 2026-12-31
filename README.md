# RocketFlightSimulator

在 Windows 或 Mac 上离线模拟模型火箭从点火到落地的全过程。你可以用内置示例看懂飞行曲线，也可以输入自己的箭体尺寸、质量和推力曲线，比较风、地形和开伞时刻对落点的影响。

**[下载 4.2.0 正式版](https://github.com/baimo0001/RocketFlightSimulator/releases/tag/v4.2.0)** · [第一次仿真](#第一次仿真) · [图文教程](docs/USAGE.md) · [手册目录](docs/README.md) · [版本说明](docs/releases/v4.2.0.md)

**4.2.0 新增**　用[飞控日志](docs/FLIGHT_LOG.md#420-上升段误差分解)分开看动力段缺口和滑行段偏差，或用[同批 HX711 试车](docs/THRUST_BATCH.md)估算峰高区间。默认物理模型保持不变。

## 下载与启动

[交互教程 HTML](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.2.0/RocketFlightSimulator-Tutorial-v4.2.0.html) · [离线手册 ZIP](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.2.0/RocketFlightSimulator-Manual-v4.2.0.zip)。下载后可以离线阅读。教程中可切换 11 条 G69 历史记录，手册解压后从 `开始阅读.html` 进入。

桌面版自带运行环境。Windows 用户打开 **设置 → 系统**，在 **系统信息** 或 **关于** 中查看“系统类型”。Mac 用户点屏幕左上角的苹果菜单，选 **关于本机**，看“芯片”或“处理器”一栏。

| 你的电脑 | 下载 ZIP 压缩包 | 完整解压后打开 |
| --- | --- | --- |
| Windows，系统类型为 x64 | [Windows x64](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.2.0/RocketFlightSimulator-Windows-v4.2.0.zip) | 文件夹中的 `RocketFlightSimulator.exe` |
| Mac，芯片为 Apple M 系列 | [Mac 版 · Apple 芯片](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.2.0/RocketFlightSimulator-macOS-arm64-v4.2.0.zip) | `RocketFlightSimulator.app` |
| Mac，处理器为 Intel | [Mac 版 · Intel](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.2.0/RocketFlightSimulator-macOS-x86_64-v4.2.0.zip) | `RocketFlightSimulator.app` |

首次打开前，下载同一版本的 [SHA256SUMS.txt](https://github.com/baimo0001/RocketFlightSimulator/releases/download/v4.2.0/SHA256SUMS.txt)，按[安装指南核对压缩包](docs/INSTALL.md#核对文件)。Windows 版未签名，请把主程序和 `_internal` 文件夹放在一起。两个 Mac 版采用临时签名，未经 Apple 公证。遇到系统提示时，请查看[首次打开](docs/INSTALL.md#首次打开)。

<a name="快速开始"></a>

## 第一次仿真

**发动机在点火后 1.50 秒燃尽，火箭还会继续上升多久？** 用新建项目的默认参数就能找到答案。

1. 打开程序，直接点右上方的 **运行仿真**。如果你已经改过参数，先点 **保存**，再点 **新建** 恢复默认值。
2. 等窗口底部显示 **仿真完成 · 已落地**。进入 **飞行仿真 → 结果与曲线**，查看页面上方的 **最高高度** 和 **仿真时长**。本例约为 **246.14 m** 和 **56.82 s**。
3. 点右侧的 **飞行事件**，找到 **燃尽** 和 **最高点** 两行。火箭在 1.50 s 时仍向上飞行，到 7.08 s 时竖直速度才降到零。两行时间相减，得到 **5.58 秒**。
4. 点 **保存**，把项目命名为 `01-无风.json`。再点 **导出报告**，选择保存位置。打开名称以 `火箭仿真报告_` 开头的新文件夹，双击 `report.html` 看图，用表格软件打开 `events.csv` 查数值。

![新建项目的飞行曲线。左上图的高度在约 7.08 秒达到峰值，右上图的竖直速度在同一时刻由正转负。](docs/images/tutorial-flight.png)

**接着只改风速。** 进入 **飞行仿真 → 仿真条件**，在 **风廓线与可复现阵风** 中把 **测风高度平均风速 / m/s** 改为 `3`。保留默认风向 0°（北风），重新运行。这次最高高度约为 240.89 m，落点在发射点以南约 149.58 m。[跟着第二课读落点坐标](docs/USAGE.md#练习二-加入北风)。

> 如果你看到的是 **56.98 s**，请看一下打开的文件。随包的 `教学演示.json` 保留了早期的重力和开伞设置。第一课使用的是 **新建** 项目。[两套参数的区别](docs/USAGE.md#常见问题)

<a name="六自由度与多级动力"></a>

## 在三维回放里看分离

选 **文件 → 仿真示例 → 三级飞行与脱离级余推**，点 **运行仿真**。在 **飞行仿真 → 结果与曲线** 点 **三维回放**，浏览器会打开本地回放页面。

![4.1.0 三维回放停在 0.700 秒。主箭的第二级正在工作，脱离的第一级仍有推力。](docs/images/tutorial-replay.png)

在右侧 **飞行事件** 中点 **第 2 级点火**，再把下方时间轴拖到约 **0.70 s**。左上方显示主箭推力约 **10.80 N**，第 1 级分离体推力约 **6.50 N**。第一级在 0.65 s 分离，到 0.75 s 才燃尽。这段时间里剩余的推力称为余推。

想从简单的例子开始，可以先看[山谷两级与六自由度](docs/USAGE.md#先看两级飞行)，再对照[三级余推的事件和数据](docs/USAGE.md#再看一级带着余推分离)。六自由度模型同时计算火箭的位置和姿态，分离后可以逐段查看。

<a name="410-飞控核对"></a>

## 用飞控记录核对仿真

飞控日志是飞行计算机按时间记录的高度、角速度和加速度计读数。软件会把这些数据和仿真结果逐帧对齐。第一次练习用软件自带的合成数据，全程无需连接设备。

1. 选 **文件 → 仿真示例 → 六自由度飞控核对（合成）**，点 **运行仿真**。
2. 等计算结束，选 **仿真 → 飞控日志核对…**，打开对话框中预选的 `合成飞控.csv`，再选择报告的保存位置。
3. 打开名称以 `飞控核对_` 开头的新文件夹，双击 `report.html`，找到 **主段飞控核对**。示例给滚转角速度加了一个固定偏差，第一张对照图标题中的均方根误差（RMSE）应约为 **0.02 rad/s**。

**试试误差分解。** 选择 **文件 → 仿真示例 → 飞控误差分解（合成）**，运行后在 **仿真 → 飞控日志核对…** 里打开 `合成偏差.csv`。查看报告的 **上升段误差分解**。已知总冲下调 20%、阻力系数上调 25%，程序估出的动力段等效缺口约为 19.65%，滑行段等效阻力面积偏高约 26.26%。实飞中，质量误差也会影响这些读数。

[逐步核对 347 帧数据](docs/FLIGHT_LOG.md) · [准备自己的飞控 CSV](docs/FLIGHT_LOG.md#数据格式) · [查找示例文件](docs/INSTALL.md#示例在哪里)

**从 4.0.0 升级时请注意高度零点。** 六自由度主段和分离体的 `altitude_m` 现在都以点火时整箭重心为零。想看当前离地多高，读 `agl_m`。旧脚本的换算方法见[高度迁移说明](docs/releases/v4.1.0.md#六自由度高度迁移)。

<a name="工作区"></a>

## 按任务查阅

| 你想做什么 | 操作指南和示例 |
| --- | --- |
| 用自己的箭体尺寸建模 | [填写尺寸、质量和推力](docs/USAGE.md#建立自己的项目) · [常见构型](docs/CONFIGURATIONS.md) · [几何阻力](docs/AERODYNAMICS.md) |
| 导入已有设计 | [OpenRocket 项目](docs/ORK_IMPORT.md) · [旧项目迁移](docs/V2_MODELS.md) · [工作台与字号](docs/UI.md) |
| 比较风和地形的影响 | [用九个点画一块坡地](docs/USAGE.md#练习三-让地面有坡度) · [比较山谷和平地](docs/USAGE.md#练习五-比较两套方案) · [运行 100 次落点散布](docs/MONTE_CARLO.md) |
| 查看开伞和分离回收 | [侧面、顶部与分段回收](docs/SEPARATION.md) · [侧面开伞](examples/上升定高侧面开伞.json) · [采样滤波](examples/采样滤波与定高反算.json) · [时间补偿](examples/时间补偿与静压误差.json) |
| 编辑点火、分离和回收时刻 | [串联动力设置](docs/releases/v4.0.0.md#串联动力) · [山谷两级](examples/山谷两级与六自由度.json) · [三级余推](examples/三级飞行与脱离级余推.json) · [山谷三级](examples/山谷三级与分段回收.json) |
| 用实测数据标定 | [首飞气压和加速度](docs/SEPARATION.md#导入最高点开伞的首飞记录) · [高度记录与阻力](docs/CALIBRATION.md) · [完整合成示例](examples/end_to_end/README.md) |
| 整理实飞记录 | [匿名数据卡](docs/FLIGHT_CARD.md) · [GPS 落点核对](examples/gps_validation/README.md) · [NDRT 双伞复算](docs/NDRT_RECOVERY.md) |
| 读懂报告和提示 | [各文件的用途](docs/USAGE.md#从报告找数据) · [模型假设](docs/MODELS.md) · [三维飞行与回收](docs/THREE_DIMENSIONAL_FLIGHT.md) · [参数检查和风速扫描](docs/VALIDITY.md) |

<a name="如何理解精度"></a>

## 运行速度与验证结果

- **4.2.0 误差分解**　[48 组注入检查](validation/development/v42/science.json)中，动力段缺口估计最大误差为 0.989 个百分点，滑行段阻力面积最大相对误差为 1.032%。[11 次 G69 复核](validation/development/v42/G69.md)只作事后诊断。推力偏低、起飞质量偏大和传感器误差仍难以区分。
- **4.2.0 跨软件对照**　[RocketPy 的 8 个预登记单级算例](validation/development/v42/C1.md)符合 64 项限值。攻角峰按空速至少 15 m/s 判定，全段另报。两个算例的全段峰值差超过 2°。适用范围见[版本说明](docs/releases/v4.2.0.md)。
- **4.2.0 发布检查**　[七项硬门和三项结论门](validation/release/v42/README.md)已预先登记。图表响应在同机对 4.1.0 与 4.2.0 各测三轮，取 P95 的中位数。[查看桌面验收记录](https://github.com/baimo0001/RocketFlightSimulator/actions/workflows/release.yml)

### 4.1.0 的历史对照

- **单次仿真耗时**　同一台 Apple M2 电脑上，每版预热一次，再交替计时各 9 次。单级平地六自由度仿真的中位耗时从 4.0.0 的 235.24 ms 降至 4.1.0 的 90.98 ms，缩短 **61.3%**。计时包括建模、积分和采样，启动、绘图和导出另计。[完整计时条件](docs/releases/v4.1.0.md#运行效率) · [三平台图表响应时间](docs/V41_CHARTS.md#410-正式版的图表响应时间)
- **桌面验收**　[4.1.0 第 63 轮验收](https://github.com/baimo0001/RocketFlightSimulator/actions/runs/52716666746)的 26 项任务全部通过。Windows x64、Apple 芯片 Mac 和 Intel Mac 各自完成 14,000 个传统构型、1,000 个扩展工程和其中 100 个工程的独立求解器复算。每个程序包的两轮自检各含 100 例，两轮结果一致。[4.0.0 对照基线](docs/releases/v4.0.0.md#单次仿真耗时)
- **跨软件对照**　用两个合成构型与 OpenRocket、RocketPy 对照。31 项中有 27 项达标，3 项峰值攻角和 1 项水平落点差超出预设限值，整体未通过。[逐项结果与原因分析](validation/development/v41/external/README.md)
- **实飞对照**　[27 次 Raven 气压记录](validation/development/v41/public/review/README.md)的峰高绝对百分误差中位数为 **12.59%**，其中 13 次在 10% 以内。各组使用的箭体和仪器不同，分别列出[两次六轴飞控记录](validation/development/v41/teensy/README.md)、[Green Eggs 飞行](validation/development/v41/green_eggs/README.md)和[早期 12 份记录](docs/V31_VALIDATION.md#公开飞行复算)。
- **科创论坛资料**　从 112 个主题整理出 [121 次飞行](validation/development/v41/kechuang/README.md)。其中 12 次的主要观测值有仪器数据或丈量依据，另 109 次来自作者报告、音视频计时或估算。由于缺少完整的飞前输入，这批资料用于查阅飞行现象，实飞误差单独用可复算的记录统计。

六自由度、地形和多级动力仍为实验模型。当前模型省略科氏力，大攻角下的气动结果仍需实测检验。落点散布图展示给定输入下的模拟结果，实际场地评估还要结合现场测量和安全要求。

<a name="310-批量散布与实飞核对"></a>
<a name="320-上升段开伞与分离回收"></a>

[上升段开伞与分离回收](docs/SEPARATION.md) · [批量散布与实飞核对](docs/V31_VALIDATION.md) · [固定网格数值对照](docs/V31_RELEASE_CRITERIA.md) · [验证资料索引](docs/RESEARCH.md)

## 从源码运行

按[源码安装步骤](docs/INSTALL.md#从源码运行)准备 Python 3.12 和 Tk。在含有 `app.py` 的目录中激活虚拟环境，运行以下命令打开桌面程序。

```sh
python app.py
```

要直接生成第一课的报告，请看[命令行演示](docs/CLI.md#两种演示输入)。标准 B 档六自由度仿真在条件满足时自动使用编译扩展，其余情况使用 Python。结果中的 `calc_path` 记录各段实际使用的计算路径。

<a name="300-批量计算与自检"></a>
<a name="20-的主要变化"></a>

[开发指南](docs/DEVELOPMENT.md) · [程序架构](docs/ARCHITECTURE.md) · [更新记录](CHANGELOG.md) · [历次版本](docs/releases/README.md) · [最新稳定版](https://github.com/baimo0001/RocketFlightSimulator/releases/latest) · [3.0 批量计算与自检](docs/releases/README.md#300-批量计算与自检) · [2.0 与 1.6 对照](docs/releases/README.md#200-与-160-的对照)

## 许可

原创代码和公开的合成示例采用 [MIT 许可证](LICENSE)。依赖、资料和图形资源的使用条件见[第三方说明](THIRD_PARTY_NOTICES.md)。
