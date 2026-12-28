# 短导轨、固定网格抽查与 OpenRocket 降落步长复核

[文档首页](README.md) · [试验登记](REVIEW_NEXT_PROTOCOL.md) · [外部降落步长](#只改变-openrocket-的降落步长) · [下一轮归因](DEPLOYMENT_SUBSTITUTION.md)

本页记录 3.0 正式版之前的一轮判定。原版、缩步版和重复运行的结果分别报告，缩步试验不替代原版验收。

> 历史范围截至 `f4a2e76`。后续判断见[3.0 开发复核](V3_REVIEW.md)。

**沿用现有数值和兼容性要求，本轮不切换到 3.0.0。** 标准 B 固定网格通过原三平台检查。原版 OpenRocket 对照的 120 例中，54 例伞降时差达到或超过 0.05 s，同状态回放 P95 也超过原线。缩小参考端步长能解释一部分偏差，未解决整程差异。[2.1.0](releases/v2.1.0-draft.md)仍为草案，固定网格继续选用，未改项目格式和主风场。独立实飞另报。

## 用户能看到的变化

### 短导轨的近地风对照

[模型敏感度](VALIDITY.md#模型敏感度提示)对短于 0.5 m 的导轨和正指数幂律风增加一次配对。仅将最低 0.3 m 的**平均风**改成从零开始的线性斜坡。实际抽取的阻尼、阵风、发射参数和主计算都保留。单次结果列出水平位移，散布开启逐次模型比较后列出中位数和最大值。无完整配对时显示未评估。提示采用既有阈值，未触发时也能看见米数。

[420 例中的 20 个适用项目](../validation/development/controls/wind.json)含 18 个零长导轨和 2 个短非零导轨。快速 LSODA 与固定网格各算一遍。40 个主落点和对照位移均与[前次风场试验](REVIEW_21.md#近地风的模型实验)逐一相同。零长导轨的固定网格位移中位数为 **3.467 m**，最大 **6.731 m**。原 192 个有导轨、幂律风项目的中位数为 **0.894 mm**。样本无法定位敏感性突变的导轨长度。0.5 m 仅决定何时显示。对照值衡量计算差异，实测误差另行评估。

### 固定网格的运行中抽查

[每 100 次预选 1 次](MONTE_CARLO.md#固定网格半步自检)，末组不足 100 次也抽 1 次。沿用同一输入，以双倍网格密度复算实际使用编译固定网格的落地样本。水平差达到 1 mm 即告警。另查最高点差、同序事件时差、状态和事件顺序。复算失败、主计算回退和数值超限分开记录。告警保留原结果，不把复算值混入统计。

[本轮 1,000 次带阵风散布](../validation/development/controls/grid.json)与[先前 ABBA 项目](GUST_TIMING.md)的输入及主落点指纹完全相同。1,000 次均走编译固定网格。10 次实际比较均完成，无告警。最大水平差 **0.00006863 mm**（第 258 次），最高点最大差 8.66×10⁻⁷ mm，同序事件最大时差 4.88×10⁻⁶ ms。这里只检查被抽中的 10 次，两档也可能有共同偏差。

另计[单批工作进程 CPU 时间](../validation/development/controls/cpu.json)。四个工作进程逐次合计 36.049664 s，其中半步复算函数占 0.651612 s，除以其余 35.398052 s 得 **1.84%**。未单独扣除选样、汇总和计时开销。实际总耗时的增量需单独计时。先前测得的 7.49 倍和 6.76 倍加速比均来自加入自检之前的版本。

## 原有判定与复查

| 检查 | 结果 |
|---|---|
| 三平台固定网格 | [Windows x64、Apple Silicon、Intel Mac 和汇总](https://github.com/baimo0001/RocketFlightSimulator/actions/runs/50635222878)通过。每台覆盖原 120 例、新 300 例和两项新功能。核对[原始 ZIP 及其指纹](../validation/development/controls/native/)，扣除运行号与提交号后，所有数值记录与前次对应平台相同。300 例相对独立步进参考最大水平差 0.00673 mm，跨平台最大 1.434×10⁻⁹ mm。 |
| 本机主计算 | [原 120 + 阵风 300 + 低裕度 12](../validation/development/controls/guard.json.gz) 共 432 行全部一致。用 v2.0.0 原读取器重跑[五种项目回环](REVIEW_21.md#项目兼容性)，5/5 一致。 |
| 外部二维落点 | [在本轮代码上重算开发端](../validation/development/controls/external/report.json)，120 行与前次开发端逐行一致。对原 OpenRocket 23.09 存档，P95 为 1.00784%，最大为 1.68621%，满足 ≤ 2% 和 ≤ 5%。 |
| 整程伞降时差 | 相对同一原存档，P95 为 **0.15762 s**，最大 **0.27495 s**，仅 66/120 严格小于 0.05 s。未通过。 |
| 同状态回放 | 原存档部署后首个记录状态起算，P95 为 **0.08790 s**，事后回放标准为 P95 ≤ 0.05 s，未通过。另有 20/120 例达到或超过 0.05 s。 |

[原始外部对照](GUST_EXTERNAL.md)始终作为验收依据。[完整数值矩阵](https://github.com/baimo0001/RocketFlightSimulator/actions/runs/50635222888)沿用原有判据。与 v2.0.0 历史混合表逐行比对时，[既有失败](GUST_DESCENT.md)仍保留，当前结果与旧版仍有差异。下面的试验针对已见工况。CI 通过表示能重现相应数据和判定，包括历史失败。

## 只改变 OpenRocket 的降落步长

保留 [OpenRocket 23.09](https://github.com/openrocket/openrocket/releases/tag/release-23.09) 原 JAR 和冻结的 Java 辅助程序。从[对应源码](https://github.com/openrocket/openrocket/blob/6c89a3c60118226e562e19625d8fd439854b1246/core/src/net/sf/openrocket/simulation/AbstractEulerStepper.java)重编译一个类，置于类路径最前。每个 JVM 用加载日志核对实际类来源。每档都跑 60 个构型、120 行，逐例核对输入指纹、事件、部署状态与回放起点。未重新拟合载荷或修改随机种子。

**首次改动影响了翻滚段。** [BasicTumbleStepper](https://github.com/openrocket/openrocket/blob/6c89a3c60118226e562e19625d8fd439854b1246/core/src/net/sf/openrocket/simulation/BasicTumbleStepper.java) 和 [BasicLandingStepper](https://github.com/openrocket/openrocket/blob/6c89a3c60118226e562e19625d8fd439854b1246/core/src/net/sf/openrocket/simulation/BasicLandingStepper.java) 共用欧拉步进基类。[第一组五档](../validation/development/controls/caps.json.gz)直接改公共常量，8 例有翻滚事件。

0.5 s 与 0.0025 s 之间，部署事件本身时刻不变，首次记录状态的时刻最大相差 0.189 s、位置最大相差 1.624 m。采用 0.0025 s 时同状态回放 P95 为 0.00890 s，整程为 0.12238 s，仍有 36 例超线。

**追加对照只限制伞降子类。** 查看首组结果后[追加登记](REVIEW_NEXT_PROTOCOL.md#追加对照限于伞降子类)。公共常量保持原值，只有 BasicLandingStepper 的初始候选步长受限。

另测原最小步长 0.001 s。[六档全部 720 行](../validation/development/controls/landing.json.gz)中，各档相对自身 0.5 s 对照的部署事件时刻完全相同。首条状态的时刻、位置、速度最大差分别不超过 1.12×10⁻¹³ s、5.48×10⁻¹² m、1.24×10⁻¹² m/s。状态仍有末位变化。

下面数值为绝对时差，单位 s。回放列均以当次 OpenRocket 部署后首次记录为初值，比较剩余着地时间。高精度解采用本程序受力、在阵风节点重启的 DOP853，rtol 为 10⁻¹²。整程列按两端各自的部署至着地时长计算。末列为整程时差 ≥ 0.05 s 的数量。

| 步长上限 | 新步进 P95 | 新步进最大 | 旧步进 P95 | 高精度解 P95 | 整程 P95 | 整程最大 | 整程超线 |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 0.5 | 0.091652 | 0.117531 | 0.015937 | 0.101753 | 0.154436 | 0.270260 | 54 |
| 0.04 | 0.006301 | 0.008451 | 0.079052 | 0.014683 | 0.139594 | 0.236483 | 35 |
| 0.01 | 0.007855 | 0.009566 | 0.090162 | 0.009352 | 0.139614 | 0.236349 | 36 |
| 0.005 | 0.008866 | 0.010612 | 0.079665 | 0.008058 | 0.139870 | 0.236566 | 36 |
| 0.0025 | 0.009479 | 0.011223 | 0.090925 | 0.007284 | 0.140000 | 0.236770 | 36 |
| 0.001 | 0.009941 | 0.011593 | 0.091744 | 0.006982 | 0.140170 | 0.236958 | 36 |

最细档同状态回放 120 例都小于 0.05 s。整程仍有 31/112 个无翻滚案例和 5/8 个翻滚案例超线。该档二维差 P95 为 0.41988%，最大 0.78029%。最后两档 OpenRocket 着地时刻之差 P95 为 0.000500 s，最大为 0.000796 s。0.04 s 档回放差最小，此后缩步时新步进差有所回升。两个算法在某一粗步长下结果相近。判断极限是否相同，还需继续缩小步长。

**事后分解。** 逐例用有符号的整程时差减去有符号的同状态时差，再对差值取绝对值。OpenRocket 着地时刻在相减时消去，留下“本程序整程伞降时长”减“从 OpenRocket 部署事件到首次记录的时间加本程序从该状态回放的剩余时间”。这项差值在六档中 P95 均为 **0.135154 s**，最大均为 **0.234260 s**，每档 36 例达到或超过 0.05 s。两列 P95 直接相减得到的是另一个统计量。

还可以将该差值拆成两段。第一段比较从部署事件到积分入口的等待时间。第二段在两种入口下都用本程序新步进，比较剩余伞降时长。对最细档的 112 个无翻滚案例，第一段最大只差 **0.000987 s**。第二段的 P95 为 **0.123282 s**，有 30 例差值达到或超过 0.05 s。8 个翻滚案例中，7 例第一段已相差至少 0.05 s。分段计算保留正负号，两段可能相互抵消。统计超限例数时应逐例合并两段偏差后再判断。

因此，参考端步长确实影响同状态比较。[逐项替换实验](DEPLOYMENT_SUBSTITUTION.md)显示，31 个无翻滚超线案例只换部署高度后全部回到线内，5 个翻滚超线案例则存在明显的速度与等待时间抵消。证据不足以认定模型等价或替换原参考。

## JVM 内重复与重新启动

[三行原版 JAR 对照](../validation/development/controls/jvm.json.gz)在常规和解释执行下各做两种安排，每格同一输入重复五次，共 60 次。每个 JVM 有独立偏好目录。各格内部部署事件时刻完全一致。下表列上轮解释执行中水平差最大的 `prospective_40_matched`。

| 执行方式 | 五次运行方式 | 不同首条状态数 | 不同落点数 | 最大水平差 / m | 最大着地时差 / s |
|---|---|---:|---:|---:|---:|
| 常规 | 同一 JVM | 5 | 5 | 0.62753 | 0.01842 |
| 常规 | 每次新 JVM | 5 | 5 | 1.16579 | 0.02283 |
| `-Xint` | 同一 JVM | 5 | 5 | 1.49506 | 0.02854 |
| `-Xint` | 每次新 JVM | 4 | 4 | 0.60623 | 0.01797 |

另外两行 `prospective_26_geometry` 和 `prospective_01_matched` 在各自每格内有 2 种和 3 种部署状态，导出落点均只有一种，着地时间最大差不超过 3.2×10⁻¹³ s。重复同一行已能观察到变化，无须先处理其他行或开启 JIT。新 JVM 中也有差异。区分进程内状态、初始化、随机量和环境的影响还需进一步试验。这三行来自指定样本。估计总体发生率需要另行抽样。

## 入口微小差异怎样传到落点

先用[同批 60 条已记录入口](../validation/development/controls/spread.json)在本程序做事后回放。每格保留五次各自的完整部署状态。运行旧步进，再用第一条旧轨迹的步进时刻重算每个入口的受力和着地根，最后用当前步进独立复算。每格首条轨迹的原步进和复用步长结果须完全一致。下表列第 40 号匹配常数阻力工况的最大两两距离，单位均为 m。

| 条件 | 部署位置 | 旧步进落点 | 复用首条步长的落点 | 新步进落点 |
|---|---:|---:|---:|---:|
| 常规，同一 JVM | 4.89×10⁻¹³ | 0.9393 | 4.26×10⁻¹³ | 3.06×10⁻¹³ |
| 常规，每次新 JVM | 7.78×10⁻¹³ | 1.4680 | 7.29×10⁻¹³ | 4.76×10⁻¹³ |
| 解释，同一 JVM | 3.70×10⁻¹³ | 1.5411 | 5.71×10⁻¹³ | 4.56×10⁻¹³ |
| 解释，每次新 JVM | 4.08×10⁻¹³ | 1.2843 | 4.56×10⁻¹³ | 6.83×10⁻¹³ |

另外两行的三种计算方法在全部格内的最大水平差均低于 10⁻¹² m。本程序的旧步进受末位变化影响，换平台重算时，以米计的结果也可能变化。

### 在 OpenRocket 内直接复用候选步长

上述事后回放只操作本程序。为检验外部程序是否也有相同的放大过程，先[登记追加对照](https://github.com/baimo0001/RocketFlightSimulator/commit/5b2be38049c874ee36bf70c141bc31b8cde4c8e3)，再用[单独的记录与复用代码](../tools/research/or_feedback.py)重编译上文同一个 Java 类。

上限保留 0.5 s。三个编号、常规和解释执行各一个独立 JVM，每个 JVM 依次从头跑十份同一输入。第 1、3、5、7、9 次正常选步，第 2、4、6、8、10 次只复用第 1 次的候选步长。所有时刻的状态、受力和最终着地根均单独计算。

[逐步记录](../validation/development/controls/feedback.json.gz)保存这 60 次新运行的每步起点时刻、自主建议步长和着地修正前实际采用的步长。以下为第 40 号匹配常数阻力工况，每组五次的最大两两差。落点为 Java 辅助程序的导出精度，0 表示导出的坐标相同。

| JVM | 选步 | 部署位置差 / m | 部署速度差 / (m/s) | 落点差 / m | 着地时差 / s |
|---|---|---:|---:|---:|---:|
| 常规 | 自主 | 6.85×10⁻¹³ | 1.60×10⁻¹³ | 0.65254 | 0.01630 |
| 常规 | 复用 | 5.09×10⁻¹³ | 1.13×10⁻¹³ | 0 | 4.26×10⁻¹⁴ |
| 解释 | 自主 | 7.38×10⁻¹³ | 1.26×10⁻¹³ | 1.31346 | 0.00822 |
| 解释 | 复用 | 3.83×10⁻¹³ | 1.07×10⁻¹³ | 0 | 5.68×10⁻¹⁴ |

自主选步时，将五次计算的同序候选步长取最大减最小。第 2 步首次出现差异，常规和解释执行分别为 3.24×10⁻¹⁶ s、1.65×10⁻¹⁶ s。第 142 步两者首次超过 1 ms，分别为 4.872 ms 和 1.076 ms。此时首条轨迹的仿真时刻约为 22.82 s，远早于着地。代码输出的 index 从零开始。

第 1 号和第 26 号工况在两种执行模式下，各组内导出的坐标均一致，自主选步时均未出现大于 1 ms 的步长差。第 40 号工况在复用步长后，初始微小差异依然存在，米级落点差消失。这支持伞降步长反馈放大末位差异的解释。两组交替运行，各自重算上升段，入口状态可能存在差异。本次试验尚未定位最初产生浮点差异的指令。其余差异的来源还需在 120 例中逐一核对。

## 独立实飞单列

[预注册草案](FLIGHT_PREREGISTRATION.md)仍待确认，独立保管人与合格的新增测量尚未落实。[台架和预测输入空表](../examples/flight_registry/README.md)支持先核对匿名编号和跨组重复，再按既有方案生成角色清单。当前 0/60 条登记，未训练、未计分。软件间的对照不计入这批实飞。实飞结果也不参与本轮版本判断。

## 来源和复算

[初始方案](REVIEW_NEXT_PROTOCOL.md)与追加方案分别在本地试验前提交。通过 GitHub 同步时逐次核对 Git 树完全相同，提交元数据和提交号有变化。归档内的 `protocol` 和 `commit` 保留实验时的本地标识，下面列出对应的公开提交。追加方案是在看过首组数据之后才提出的。

| 内容 | 测量中的本地提交 | 对应公开提交 |
|---|---|---|
| 初始方案 | `7a1cc4b` | [5962e18](https://github.com/baimo0001/RocketFlightSimulator/commit/5962e18a8e0131e236c5a266de62abe033f5ab03) |
| 公共步长、JVM 脚本 | `27ae8ab` | [544b223](https://github.com/baimo0001/RocketFlightSimulator/commit/544b22328c892d6e971362da550532aabb904077) |
| 伞降子类追加方案 | `8ebd6f4` | [0e6f065](https://github.com/baimo0001/RocketFlightSimulator/commit/0e6f065ff911d7645fe3579f9dee8e4e47c90653) |
| 限于伞降子类的脚本 | `5c0c104` | [6a32451](https://github.com/baimo0001/RocketFlightSimulator/commit/6a324513701bdb9c6b530613bb1216f3e7d4954d) |
| 产品与三平台测试 | 本机复测与公开提交相同 | [b3ffe30](https://github.com/baimo0001/RocketFlightSimulator/commit/b3ffe3011adcc278591de52b00de3a2ab199db5b) |

Python 3.12，仓库根目录。以下命令只读存档、复核指纹和计算统计量。事后分解与相邻步长比较在采集完成后加入。

```sh
python -m tools.research.or_controls caps
python -m tools.research.or_controls landing
python -m tools.research.or_controls jvm
python -m tools.research.or_feedback
python -m tools.research.gust_external --archive validation/development/controls/external
python -m pytest -q tests/test_or_controls.py tests/test_controls_archive.py tests/test_or_feedback.py
```

本机重跑使用编译扩展。千次计时需要 Tk，五种文件回环需要 v2.0.0 的 Git 对象。Java 复测须准备相同指纹的 JAR，缩步另需上文链接的 AbstractEulerStepper.java 源文件。每次选择新目录或新文件。原版 JAR、上游源码与编译类均未打入应用。

```sh
python tools/build_native.py build_ext --inplace
python -m tools.research.product_controls
python -m tools.research.grid_cost outputs/new-grid --run
python -m tools.research.product_controls --grid outputs/new-grid
python -m tools.research.friction_review --run --output outputs/new-guard.json.gz
python -m tools.research.project_reader
python -m tools.research.gust_external --output outputs/new-development
python -m tools.research.or_controls caps --jar "$OR_JAR" --source "$OR_SOURCE" --output outputs/new-caps.json.gz
python -m tools.research.or_controls landing --jar "$OR_JAR" --source "$OR_SOURCE" --output outputs/new-landing.json.gz
python -m tools.research.or_controls jvm --jar "$OR_JAR" --output outputs/new-jvm.json.gz
python -m tools.research.deployment_spread
python -m tools.research.or_feedback --jar "$OR_JAR" --source "$OR_SOURCE" --output outputs/new-feedback.json.gz
```
