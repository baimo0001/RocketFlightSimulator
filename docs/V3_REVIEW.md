# 3.0.0 开发复核

[文档首页](README.md) · [开发登记](V3_PROTOCOL_GUIDE.md) · [两轮判定](#两轮结果与停止判定) · [3.0 正式版](releases/v3.0.0.md)

本页记录 3.0.0.dev1 阶段的选择。3.1.0 对批量默认值的更改见[新版放行记录](V31_VALIDATION.md)。

2026-12-21 · [开发版说明](releases/v3.0.0-draft.md) · [试验登记](V3_PROTOCOL_GUIDE.md) · [逐例结果](../validation/development/v3/summary.json)

**跳过 2.1.0，本轮版本为 3.0.0.dev1。** 新项目沿用快速 LSODA，固定网格由用户主动选择。兼容研究按计划完成两轮，独立几何补丁未进入应用。原版 OpenRocket 23.09 的[历史失败](REVIEW_NEXT.md)继续保留，整程伞降时差有 54/120 例达到或超过 50 ms，同状态回放 P95 为 87.90 ms。独立实飞仍为 0/60，方案待确认，尚无独立保管人。

## 双重抽查与默认值

新加的 LSODA 抽检能够发现两档固定步长都有的部分偏差。[首批结果](../validation/development/v3/grid.json)与[原主落点](../validation/development/controls/grid.json)逐行一致。

原阵风基准、种子 20261207、四进程，重复运行同一批 1,000 次。十次半步状态、数值和抽样序号都与原记录一致。第 454、764 次的 LSODA 水平差分别为 0.00296、0.01512 mm。两次复跑的抽查值相同，无告警或回退。1,000 次计算中只有两个不同的 LSODA 对照，独立核对数按两个统计。

工作进程总 CPU 时间扣除两项复算后作为分母。[第一批](../validation/development/v3/cpu.json)半步和 LSODA 分别增加 1.81%、2.12%，同时运行了 Java 试验。[复测](../validation/development/v3/cpu_repeat.json)分别增加 1.81%、2.15%。两项合计约 3.9% 至 4.0%。这两批没有重测与快速档的全流程加速比。

以下保留 3.0 的历史记录。3.1.0 已改用[一次性全量验收](V31_RELEASE_CRITERIA.md)。

[三平台工作流](https://github.com/baimo0001/RocketFlightSimulator/blob/v3.0.0/.github/workflows/nightly-grid.yml)按 UTC 日期确定 1,000 个新构型，先在 Apple Silicon 归档一次自适应 DOP853 参考，再由三平台各自计算候选，最后比较三组参考差和三组跨平台差。原有 120 + 300 例[固定回归](https://github.com/baimo0001/RocketFlightSimulator/actions/runs/50716259539)另行保留。

首批构型为 1000000 至 1000999，本机原生 arm64 全部通过。[远端试跑](https://github.com/baimo0001/RocketFlightSimulator/actions/runs/50716564815)的 5 个作业均通过。

Windows x64、Intel Mac、Apple Silicon 的[六组比较](../validation/development/v3/native.json)各 1,000 例，零失败，着地状态、事件、标记和判定一致。三平台相对参考的最大水平差为 0.02644 mm，峰高差为 0.00644 mm，事件时差为 0.00134 ms。平台间最大水平差为 1.79 × 10⁻⁹ mm 以内。本机和这次推送均不计夜数。

[GitHub 定时任务](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)只在默认分支运行。开发分支的推送与手动检查不计，当前进度为 0/14 夜。计划时间为 UTC 19:37。连续 14 个有效夜晚后才评审是否改默认，代码不会自动改档。若假定 14,000 个构型独立同分布且全部零失败，单侧 95% 上界为 0.0214%。这项统计只适用于规定的数值对照分布。

## OpenRocket 自身的散布

[RK4SimulationStepper](https://github.com/openrocket/openrocket/blob/6c89a3c60118226e562e19625d8fd439854b1246/core/src/net/sf/openrocket/simulation/RK4SimulationStepper.java)使用随机力矩。固定阵风和其他输入，原版 JAR 与[冻结助手](../validation/development/v2.0.0/tools/OpenRocketReference.java.txt)只改变 simulation_seed，取 12345 至 12352。列出每组八次中最高点和部署高度的极差，以及水平位置最大两两距离。部署状态取实际回调。原始记录见[64 次运行](../validation/development/v3/seeds.json.gz)。

| 构型 | 峰高 / mm | 部署高度 / mm | 部署水平 / mm | 落点 / m |
|---|---:|---:|---:|---:|
| 35_matched | 1.918 | 2.031 | 2.517 | 1.53250 |
| 24_geometry | 1.348 | 1.470 | 1.828 | 0.00690 |
| 30_geometry | 0.098 | 0.048 | 0.929 | 0.00103 |
| 01_matched | 0.164 | 0.149 | 1.360 | 0.00150 |
| 06_geometry | 0.097 | 0.021 | 2.069 | 0.00213 |
| 11_geometry | 0.093 | 0.149 | 2.090 | 0.00269 |
| 40_matched | 0.886 | 0.977 | 2.773 | 1.49699 |
| 53_matched | 0.205 | 0.232 | 1.014 | 0.47789 |

部署事件的时间戳在各组内相同。最大部署速度差为 0.000453 m/s。原版在同种子下也有[步长反馈放大](REVIEW_NEXT.md#在-openrocket-内直接复用候选步长)，无法把本表落点差全部归给随机力矩。最初的浮点差异来源未定。未在 Python 复刻 Java 随机序列。

## 细步长对照端

上游推荐值为 0.05 s，冻结助手使用 0.002 s。只在[隔离的 Java 构建](../tools/research/or_v3.py)关闭随机力矩，伞降上限为 0.001 s。原助手已有部署回调。[事件引擎](https://github.com/openrocket/openrocket/blob/6c89a3c60118226e562e19625d8fd439854b1246/core/src/net/sf/openrocket/simulation/BasicEventSimulationEngine.java)在步进后处理已到期事件，而[欧拉步进器](https://github.com/openrocket/openrocket/blob/6c89a3c60118226e562e19625d8fd439854b1246/core/src/net/sf/openrocket/simulation/AbstractEulerStepper.java)没有用传入的最大步长截断翻滚段。

让这段积分停在队首事件后，三档各 8 个翻滚案例的计划时刻与实际回调时刻均一致，旧记录最大相差 189.675 ms。其余 112 行在最细档仍可相差 0.9873 ms。回放用实际回调时钟，整程用事件时钟。研究构建只在临时目录加载编译类，逐 JVM 核对来源。

| 两档上升步长 / ms | 峰高差 P95 / mm | 峰高最大差 / m | 伞降时长差 P95 / ms | 水平落点差 P95 / m |
|---|---:|---:|---:|---:|
| 5 与 2 | 60.95 | 2.15845 | 12.554 | 0.43793 |
| 2 与 1 | 29.72 | 0.30801 | 5.699 | 0.11915 |

最细两档在 35_matched 上的峰高仍差 0.308 m，因此称为细步长对照，未证实逐例收敛。没有据此推断实飞精度。

## 两轮结果与停止判定

以 1 ms 上升档为主对照，两个版本使用同一批 120 行和同一份[部署回放](../validation/development/v3/callback.json)。第 2 轮仅引用[独立编译的 23.09 双修正](../validation/development/controls/ascent/compiled.json)，两项修正不影响伞降回放。四项均须通过。

| 绝对差 | 判据 | 开发版 | 隔离补丁 |
|---|---:|---:|---:|
| 同状态各系数最大值 | ≤ 0.001 | 0.949560 | 0.000243 |
| 最高点 P95 | ≤ 50 mm | 567.534 mm | 46.649 mm |
| 同状态回放 P95 | ≤ 15 ms | 9.363 ms | 9.363 ms |
| 整程伞降时差 P95 | ≤ 50 ms | 134.037 ms | **51.784 ms** |

[部件网格](../tools/research/DragGrid.java)覆盖 60 个几何构型、4 个马赫数、6 个攻角和 3 个高度，共 4,320 点。按各部件的实例数加总，统一用参考端雷诺数。原模型箭体摩擦最大差 0.004792，轴向系数最大差 0.949560，后者包含 80° 的大攻角试验点。联动后箭体摩擦最大差 0.000141，尾翼摩擦 0.000047，头锥压差 0.000015，尾翼压差、过渡段压差和底阻均小于 10⁻¹²，总阻力最大差 0.000187。网格没有衡量法向力和动态姿态误差。

整程绝对差 ≥ 50 ms 的行数由 36 减至 7。下表为本程序减细步长对照，列出隔离补丁全部剩余案例和此前回归的 54 号。

| 构型 | 峰高差 / mm | 同状态时差 / ms | 整程时差 / ms |
|---|---:|---:|---:|
| 19_geometry | 7.63 | −4.83 | +51.64 |
| 25_matched | 29.95 | +9.13 | +56.88 |
| 25_geometry | 5.82 | +9.34 | +54.47 |
| 30_matched | 42.26 | −3.28 | +83.03 |
| 30_geometry | 8.40 | −0.57 | +110.40 |
| 35_matched | −1068.04 | −2.68 | −182.89 |
| 35_geometry | −1006.15 | −2.74 | −174.47 |
| 54_geometry | 1.34 | −1.62 | +14.59 |

- 19、25 和 30 号的五行均有翻滚。对齐回调后，同状态差均小于 10 ms，整程仍超线。残差集中在部署前状态及其传递，无法唯一归到某个阻力部件。25_geometry 从 −27.38 ms 变为 +54.47 ms，新增失败。54_geometry 从 −62.13 ms 变为 +14.59 ms，在这组对照下回到线内，先前对照中的两项回归照录。
- 35 号有效导轨为 0.4 m，两种阻力都保留。[原逐事件表](../validation/development/controls/ascent/stages.csv)在几何离轨点的速率分别为 7.57442 与 7.57432 m/s（匹配）、7.56709 与 7.58592 m/s（几何）。原峰高差分别为 −1.37574 与 −0.39139 m。匹配模式燃尽三维速度差 0.47042 m/s，换入燃尽全状态后峰高残差为 +7.81 mm。它对上升步长也很敏感，分析时需同时考虑步长和阻力公式的影响。

两轮已结束，停止扩样，保留已知差异。问题记录用于追踪复现条件，模型等价性需另行证明。

## 复算与来源

[试验登记提交](https://github.com/baimo0001/RocketFlightSimulator/commit/709e52a60c2ee7e15a5f4f6250476a0e323d227c)与测量前本地提交 34fe546 的 Git 树相同。采集时核对原项目生成的完整输入字节。首次 Linux 离线复核重新生成的文本未通过原指纹检查。改为核对采集机器重建的有序清单指纹，包含编号、原指纹、唯一附加参数及修改后指纹。跨平台差异的具体来源尚未定位。保留现场字节检查和文件篡改测试。

```sh
python -m tools.research.or_v3_review
python -m pytest -q tests/test_or_v3.py tests/test_product_controls.py
```

复算 3.0 历史样本须使用 [v3.0.0 对应脚本](https://github.com/baimo0001/RocketFlightSimulator/blob/v3.0.0/tools/ci/nightly_grid.py)。独立实飞另见[私有登记和封存说明](../examples/flight_registry/README.md)。

重新采集需要冻结的 23.09 JAR 和上游对应提交的 AbstractEulerStepper.java、RK4SimulationStepper.java 放在指定源目录。以下命令均使用新文件，归档保留 [JVM 证据、事件、状态与部件网格](../validation/development/v3/refined.json.gz)，不分发上游 JAR 和编译类。

```sh
python -m tools.research.or_v3 seeds outputs/new-control/seeds.json.gz --jar "$JAR"
python -m tools.research.or_v3 refined outputs/new-control/refined.json.gz --jar "$JAR" --source "$SOURCE_DIR"
python -m tools.research.or_v3_review --folder outputs/new-control --recompute
```
