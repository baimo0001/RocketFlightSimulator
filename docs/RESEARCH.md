# 研究资料索引

[文档首页](README.md) · [验证指南](VALIDATION.md) · [版本索引](releases/README.md) · [开发工具](../tools/README.md)

先确认比较对象，再读误差和通过率。**两个求解器算得接近、两套软件输出一致、模型能预测实飞**，需要三类不同的对照。各页保留当时的输入、分母和判定。下文将预先约定的方案、原结果和看过数据后的分析分开列出。

## 4.0.0 如何核对一组结果

| 想核对的内容 | 查阅位置 | 关键读数 |
| --- | --- | --- |
| 默认项目能否复算 | [第一课](USAGE.md#练习一-模拟一次无风飞行) | 燃尽、最高点、开伞和落地的时间与高度 |
| 分离体在哪个高度接触地面 | [地形和高度基准](releases/v4.0.0.md#离线地形) | 一级分离时的重心高度，地形高程与离地高度，以及 12 个助推级构型的 15 条轨迹 |
| 两个箭段何时同时输出推力 | [三级示例](USAGE.md#再看一级带着余推分离) | 分离与燃尽时刻、两段各自的推力与冲量 |
| 扩展模型的计算开销 | [分步计时](releases/v4.0.0.md#单次仿真耗时) | 同一台电脑上 9 轮计时的中位数 |
| 三个平台是否算出相近结果 | [4.0.0 验收](releases/v4.0.0.md#400-发布验收门槛) | 传统构型与扩展工况分别统计，按部件核对事件、落点和最高点 |

## 3.1.0 可以核对什么

| 问题 | 已有结果 | 证据与限制 |
| --- | --- | --- |
| 批量默认值能否改为固定网格 | 14,000 个不同构型，三平台六组配对均通过 | [放行标准](V31_RELEASE_CRITERIA.md) · [全量测量](V31_VALIDATION.md#310-全量数值验收) · [汇总数据](../validation/development/v31/grid-310.json)。与自适应参考的最大水平差为 0.04459 mm，部分工况超过 0.01 mm。 |
| 实际能节省多少时间 | 三平台、两个项目各 9 组交替计时 | [正式计时与区间](V31_VALIDATION.md#310-三平台计时) · [批次数据](../validation/development/v31/timing-310.json.gz)。两个项目均无回退。压力组有 411/750 次回退。 |
| Windows 缺预览的原因 | 编译路径曾在返回曲线后按超时丢弃结果 | [原因与复测](V31_VALIDATION.md#windows-编辑时的预览)。完整图先完成时可以直接显示。 |
| 快速档跨构建为何不同 | 复核的 6 例首次步长分叉均在动力上升段 | [逐步定位](V31_VALIDATION.md#快速档跨构建差异) · [轨迹差异](../validation/development/v31/fast_divergence.json)。结论限于所查样本。 |
| 能否推断实飞落点误差 | 12 份公开记录的最高点绝对相对误差中位数为 5.87% | [公开记录的复算口径](V31_VALIDATION.md#公开飞行复算)。估计独立实飞覆盖率还需补充已确认的落点记录。 |

## 实飞与回收

### NDRT 2020 的同一次双伞飞行

从 400 m 降到 50 m，高度计记录用时 17.476 s，内置固定网格用时 28.470 s。三个分析依次使用同一条记录，样本量仍为一次飞行。

1. [核对原始高度和加速度](NDRT_RECOVERY.md)。先区分高度突跳、减速转折和实际弹出信号，再从短稳定段估计有效阻力面积 CdA。加速度记录没有覆盖开伞。
2. [对比纯延时和渐进充气](NDRT_OPENING.md)。保留公开 CdA，分别看 167.64 → 80 m 和 80 → 50 m 两段。这条高度曲线只反映整体变化。分别识别弹出和伞绳拉直时刻需要额外的事件记录。
3. [约束入段速度并检查 50 m 以下的留出段](NDRT_RESPONSE.md)。区分垂直风、高度计响应和阻力建立的影响。约 10 s 是模型拟合得到的等效时间，实际充气时长需由独立记录确认。3.1.0 保留了原默认值。

[观测与回放数据](../validation/development/v31/) · [公开记录来源](../validation/rules_v2/public_sources/) · [回放脚本与命令](../tools/README.md)

### 新记录怎样进入验证

- 一条已有记录可以按[数据卡](FLIGHT_CARD.md)整理。用过该记录拟合 k 的预测要和独立预测分开。
- 有飞前散布预测时，按[GPS 流程](../examples/gps_validation/README.md)先封存，再揭盲核对。最高点、确认落点和椭圆覆盖率分别计数。
- [独立最高点预注册草案](FLIGHT_PREREGISTRATION.md)计划 15 个构型组、每组 4 次。[登记表和封存程序](../examples/flight_registry/README.md)用于准备资料。计划样本量和实际完成的飞行数分别列出。

## 数值方法、速度和稳定性

| 研究阶段 | 从哪里读 | 重点 |
| --- | --- | --- |
| 首轮内核优化 | [开发测量](DEVELOPMENT_VALIDATION.md) → [扩展判定规则](REVIEW_PROTOCOL.md) → [配对复核](KERNEL_REVIEW.md) | 比较计算路径、诊断量、Sobol 抽样方差及界面响应。[数据字段说明](../validation/development/review/README.md) |
| 第一版固定网格 | [兼容伞降时钟](GUST_DESCENT.md) → [原协议下的复查](MESH_FOLLOWUP.md) | 兼容模式的跨平台差异和收敛问题，保留原有失败。 |
| 标准 B 固定网格 | [第二版协议](FIXED_V2_PROTOCOL.md) → [三平台对照](FIXED_V2.md) → [事件和收敛](FIXED_V2_CONVERGENCE.md) | 独立步进的参考、步长加密和跨平台差异分开读。 |
| 限步与计时 | [固有角频率](FREQUENCY_TANGENT.md) · [早期阵风计时](GUST_TIMING.md) | 区分频率诊断量、工作进程 CPU 时间和用户等待时间。 |
| 3.0 交付 | [试验登记](V3_PROTOCOL_GUIDE.md) → [开发复核](V3_REVIEW.md) → [发布标准](V3_RELEASE_CRITERIA.md) → [版本说明](releases/v3.0.0.md) | 3.0 的固定网格需手动选用。原定时分批方案已由 3.1.0 一次全量验收替代。 |

## OpenRocket 对照与偏差定位

先读[导入器边界](ORK_IMPORT.md)与[兼容模型](V2_MODELS.md)。原版软件、开发补丁、同一入口回放和完整飞行的结果必须分别解释。

| 要追查的差异 | 阅读顺序 |
| --- | --- |
| 短导轨强风时落点偏移 | [1 m 导轨诊断](SHORT_RAIL_DIAGNOSIS.md) → [按构型分层和离轨回放](RAIL_STUDY.md) → [原始工况表](../validation/rail_study/main.csv) |
| 伞降时差为何未通过 | [原版 120 例复核](GUST_EXTERNAL.md) → [近地风与步长方案](REVIEW_NEXT_PROTOCOL.md) → [仅修改外部降落步长的结果](REVIEW_NEXT.md) |
| 缩步后还差在哪里 | [入口替换方案](DEPLOYMENT_PROTOCOL.md) → [36 例事后归因](DEPLOYMENT_SUBSTITUTION.md) → [31 例无翻滚上升段](ASCENT_STAGES.md) |
| 原 2.1 候选试验 | [冻结登记](REVIEW_21_PROTOCOL.md) → [近地风、收敛与回放](REVIEW_21.md) → [归档说明](releases/v2.1.0-draft.md) |
| 几何修正是否采用 | [3.0 的对照结果](V3_REVIEW.md) · [外部引擎研究补丁](patches/or23-geometry.patch)。补丁未并入应用。 |

原版 120 例中有 54 例部署至落地时长差至少 0.05 s，同状态回放绝对时差 P95 为 0.08790 s。两项时间要求仍未通过。P95 表示第 95 百分位数。原版判定以原版引擎的结果为准，修改版的结果单独列出。

## 历史验收与提示规则

- **1.x 系列**　[独立物理核验与构型矩阵](VALIDATION.md) · [归档图表与数据](validation/)。旧报告的落点距离差与后来的二维位置差定义不同。
- **早期误差预警**　[42% 误报率的分母](VALIDITY_ERROR_ANALYSIS.md) → [横流与预警 v2](ERROR_WARNINGS_V2.md) → [连续姿态与预警 v3](REVIEW_V3.md)。此处 v2、v3 表示规则轮次。当前产品输出[模型敏感度](VALIDITY.md#模型敏感度提示)。
- **2.0 系列**　[问题清单](V2_ISSUES.md) → [原判定](V2_VALIDATION.md) → [事后调整](V2_POSTHOC.md) → [阵风、提示率与桌面补测](V2_FOLLOWUP.md) → [交付与跨架构记录](V2_DISTRIBUTION.md)。后续分析未覆盖原始判定。

## 早期设计材料

这些文件记录当时的设计选项和待办项。使用软件时以[当前手册](README.md)与对应的[正式说明](releases/README.md)为准。

- [1.2.1 桌面性能计划](superpowers/plans/2026-12-02-v121-performance.md) · [1.2.2 重绘延迟诊断](plans/2026-12-02-ui-paint-latency.md)
- [1.3.0 散布规格](superpowers/specs/2026-12-07-monte-carlo.md) · [实现计划](superpowers/plans/2026-12-07-monte-carlo.md)
- [横流与误差预警 v2 计划](plans/2026-12-12-rules-v2.md)
