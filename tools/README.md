# 工具入口

[文档首页](../docs/README.md) · [命令行教程](../docs/CLI.md) · [开发环境](../docs/DEVELOPMENT.md) · [研究资料](../docs/RESEARCH.md)

从仓库根目录运行，使用与应用相同的 Python 3.12 环境。安装依赖后可执行 `python tools/build_native.py build_ext --inplace` 生成可选扩展。应用参数见 `python app.py --help`。研究脚本有的读取归档，有的会写出文件或启动长时间计算。复算请用新目录，保留原始快照。

## 3.1.0 常用入口

| 任务 | 从哪里开始 | 核对结果 |
| --- | --- | --- |
| 全流程教学 | [合成数据与命令](../examples/end_to_end/README.md) | `summary.json`、叠图和分层计数 |
| 离线手册 | [打包清单](ci/bundle_docs.py) · [检查方法](../docs/DEVELOPMENT.md#核对文档与离线手册) | `build/user-manual` |
| 固定网格全量对照 | [工作流](../.github/workflows/continuous-grid.yml) · [冻结范围](../docs/V31_RELEASE_CRITERIA.md) | 按构型索引核对六组结果 |
| 计时与高速开伞 | [分组计时和复算](../docs/V31_VALIDATION.md#复现与放行范围) | 固定网格与快速档的全程用时、每批回退数 |
| NDRT 同一飞次 | [原始通道](../docs/NDRT_RECOVERY.md#复核) → [展开回放](../docs/NDRT_OPENING.md#复算和数据) → [响应和留出段](../docs/NDRT_RESPONSE.md#数据和复算) | 三份 JSON 与两份逐点 CSV |
| 实飞预测核对 | [GPS 工具](../examples/gps_validation/README.md) · [分组登记](../examples/flight_registry/README.md) | 封存单、独立保存的指纹及揭盲后评分 |

## 模块与历史命令

| 目录或命令 | 用途 |
|---|---|
| `tools/ci/` | 日常 Ruff、开发源码指纹、配对平台比较、离线手册打包 |
| `tools/research/` | 兼容模式步长回放、OpenRocket 入口扰动、后验推断和散布研究 |
| `tools/research/archive/` | 13 个独立的一次性导出、复核和计时脚本。沿用原模块名，如 `python -m tools.v2_chart 项目.json 时延.json` |
| `tools.v2_invariants`、`tools.v2_parity` | 兼顾原验证矩阵和新增四组合矩阵 |
| `tools.verify_presets`、`tools.verify_fixed` | 千组数值档位配对和 120 个固定网格构型 |
| `tools.benchmark_trial`、`tools.benchmark_chart_phases` | 单次飞行阶段剖析、标称曲线和敏感度两处时延 |
| `tools.benchmark_dispersion`、`tools.benchmark_pool` | 真实窗口端到端计时、隔离测量进程启动与分批粒度 |
| `tools.benchmark_sampling` | 20 个种子分别用 512 个 Sobol 点和 2,000 个独立伪随机样本 |
| `tools.v2_followup_audit`、`tools.v2_release_check` | 验证 v2.0.0 的历史记录与当前开发指纹，不作新版本放行判定 |

与冻结协议、Java 适配器、模板或归档清单有路径依赖的 `rail_*`、`v2_*` 脚本暂留原位。移入归档目录的脚本可用原来的 `python -m tools.模块名` 方式执行。若按文件路径调用，请改用新目录。

## 三参数后验与剖面似然

```sh
python app.py --check-card flight.json
python -m tools.research.posterior project.json flight.json priors.json outputs/fit --seed 12345
```

输入是一份标准模型项目、带风场与高度时序的 T2 卡和独立的先验文件。项目推力曲线的发动机应与卡片相同，工具只核对先验与卡片中的 `motor` 文本。时间从模型点火时刻起算，高度相对发射点。拟合窗须事先选定，并检查时钟、基线、单位和饱和段。卡片风速转换为东、北分量后按高度插值，阵风关闭。验证集只用于评估，拟合使用单独的训练集。

以下数值仅演示 JSON 格式，不是台架实测或推荐先验。

```json
{
  "motor": "synthetic-demo",
  "batch_impulse_ns": [22.989, 23.7, 24.411],
  "k_mean": 1.0,
  "k_sd": 0.15,
  "scale_sd_kg": 0.001,
  "altitude_sigma_m": 1.0,
  "residual_tau_s": 0.2
}
```

- 全局阻力倍率 k、推力倍率、起飞质量偏置分别有截断正态先验。后两者的中心和尺度来自同批总冲样本相对项目总冲的均值与样本标准差，以及实测起飞质量与项目质量的差和称量标准差。质量偏置折算为整条质量、惯量与质量流率曲线的共同倍率，重心不随之移动。
- 高度残差采用给定标准差与指数时间相关，高度观测的不等间隔通过相邻创新白化处理。相关时间为 0 时才是假定独立。没有额外把同一曲线的最高点当成独立数据。
- 从后验众数出发，使用局部雅可比矩阵确定固定提议协方差。四条随机游走 Metropolis 链各预热 500 步、保留 2,500 步。每次候选都调用前向模型，超出参数边界的候选直接拒绝。`chains.npy` 的轴依次是链、样本、参数。
- `posterior.json` 提供接受率、经典分链 R̂、边际分位数、最大似然和剖面。剖面固定一个参数，在其最大似然估计附近正负两个先验标准差内逐点重新拟合另外两个参数，目标函数不含先验。若出现明显负的 Δχ²，需检查局部极小值。剖面平坦或未闭合时，参数的可辨识性仍待检验。分链 R̂ 只是一项诊断，还要检查链图、有效样本量和独立数据检验。
- `--fixed` 仅对编译扩展支持的标准 B 档开放。先用短链检查流程，正式标定使用经收敛诊断的采样结果。该入口不改动界面中的原单参数标定。

## 散布研究

```sh
python -m tools.research.dispersion_effects project.json effects.json --config mc.json --n 1024 --seed 321
python -m tools.research.dispersion_effects project.json rare.json --config mc.json --n 4096 --zone 0 --shifts '{"wind_speed_m_s":2}'
```

`mc.json` 是散布配置对象。研究模式使用所有数值落点。任一试验缺失落点时整批报错，避免删除行后破坏配对。默认采用项目求解器，可显式选择 `--fixed`。零方差输入不计入维数，阵风序列、随机阻尼和高度残差各作为一个随机输入组。

- 无 `--shifts` 时使用加扰 Sobol 设计和 Jansen 方差估计。两张独立坐标块和逐列交换块共需 (d + 2)N 次仿真，20 维、N = 1,024 时为 22,528 次。输出东、北及离发射点距离的一阶和总效应。有限样本的估计允许越过 [0, 1]，零方差输出记为空。多次更换扰动种子后再比较排序。
- 有 `--shifts` 时使用独立的重要性采样。针对预先选定的圆形区域，原标准正态和均值平移后的正态各占一半。平移量为逆分布变换前的标准差单位，方向需预先选择，`--zone` 从 0 开始。按目标密度与混合密度之比加权，再除以全部试验次数。输出估计、标准误、平均权重、有效样本量和提议分布命中数。未命中时标准误留空，概率范围请结合样本量和相应的区间上限判断。不要把提议分布命中频率直接当作区域概率。

## 开发复核的重放入口

先构建本机扩展，环境和依赖见[开发指南](../docs/DEVELOPMENT.md)。以下命令分别输出原始记录或汇总表。建议在空的结果目录中运行，避免覆盖本地实验。

```sh
python -m tools.research.review_platforms
python -m tools.ci.fixed_platform platform.json
python -m tools.ci.fixed_gust mac-local.json --platform macOS-arm64
python -m tools.research.frequency_tangent frequency.json
python -m tools.ci.compatibility compat600.json --workers 4
python -m tools.verify_diagnostics matrix.json --workers 4
python -m tools.verify_diagnostics wind.json --wind --workers 4
python -m tools.verify_mesh mesh.json --workers 4
python -m tools.research.exposure_check exposure.json
python -m tools.research.review_outliers outliers.json
python -m tools.research.descent_refinement descent.json --workers 4
python -m tools.research.sampling_curve study.json --workers 4
python -m tools.research.plot_sampling study.summary.json sampling.png
python -m tools.research.review_tables
```

- `fixed_platform` 在本机重跑 120 个冻结项目，默认与仓库里的第二版 Apple Silicon 基准比较。第一版仍供历史重放。原生 arm64 上可用 `--freeze` 指定新的输出路径，已有文件受保护。
- `fixed_gust` 按[第二版协议](../docs/FIXED_V2_PROTOCOL.md)重跑 300 个阵风构型，共用已冻结的自适应参考。上例适用于 Apple Silicon，Intel Mac 和 Windows x64 要分别选 `macOS-x86_64` 和 `Windows-x64`。产品预设为 `fixed`，只在编译版标准 B 内置模型生效，其他请求回退 LSODA。验证脚本同时检查实际求解器，内部参数 `fixed_mesh=True` 遇到不支持的路径仍会报错。
- `frequency_tangent` 用 Python 和编译版复核两个已知低速异常，检查接受节点的[邻接间断标记](../docs/FREQUENCY_TANGENT.md)。
- `verify_diagnostics` 复用同一个 reference，保留落点、事件、各组标志、门槛判断、各诊断量和实际求解路径。多构型报表分开显示标准和兼容，不以兼容模式的落点统计放宽标准模式门槛。原 1,000 对风场和 1,000 个构型使用不同种子。
- `sampling_curve` 在每个种子中只抽一次 2,048 点，先检查全量再计算前缀。可将 `--shard 0` 至 `--shard 9` 的输出分别命名为 `shard-0.json` 至 `shard-9.json`，然后执行 `python -m tools.research.sampling_curve study.json --merge 分组目录`。独立同分布的区间不适用于单个 Sobol 网格。跨加扰重复的标准误保存在每个统计量的 `replicate_se` 字段中。
- `review_platforms` 读取两轮原生平台归档，重算原 90 例和扩展 600 例的配对报告。归档一致只说明复算结果相符，报告中的超限项仍然保留。
- `review_tables` 默认只读仓库中已留存的本机及 Linux 数据并核对汇总。压缩的逐例 JSON 可以用 Python 的 `gzip.open(path, 'rt')` 读取。样例编号从 0 起，配对实验的索引与项目指纹须同时匹配。

### 图形时间线与千次墙钟

在桌面会话中从对应源码目录调用同一份开发版计时脚本，`PYTHONPATH` 指向被测目录。v2.0.0 的源码取自提交 `eaec77d`，在其独立目录构建扩展。启动新进程前设置 `OMP_NUM_THREADS=1`、`VECLIB_MAXIMUM_THREADS=1` 和 `OPENBLAS_NUM_THREADS=1`。以下示例用于当前源码。

```sh
python -m tools.benchmark_chart_phases chart.json --preset fast --count 8
python -m tools.benchmark_chart_phases elapsed.json --preset fast --count 8 --after-preview
python -m tools.benchmark_dispersion --engine lsoda --workers 4 --trials 1000 --hidden --output run-lsoda
python -m tools.benchmark_dispersion --engine fixed --workers 4 --trials 1000 --hidden --output run-fixed
python -m tools.research.gust_timing run-gust-abba --trials 128
python -m tools.research.gust_timing run-gust-pair --trials 1000 --pair
```

旧版图形计时选 `--preset reference`，开发版分别测 `reference` 与 `fast`。立即运行会取消预览计时器，加 `--after-preview` 才等预览执行后提交。时间线使用同机单调时钟，`returned_s` 标记主进程 Future 就绪，`curve_s` 标记完整图像呈现。旧版散布选 `--engine release`。新旧版本均通过真实窗口运行、出图和导出，`--hidden` 把窗口透明度设为零。当前源码的 `--engine fixed` 通过公开的散布预设选择固定网格，旧开发版本缺少该预设时仍可用原无阵风注入方式复算。每轮逐行核对实际路径。单批计时可加 `--gust` 启用 OU 阵风。

`gust_timing` 在同一构型上依次独立启动 LSODA、固定网格、固定网格、LSODA 四次。加 `--pair` 后只执行固定网格和 LSODA 各一次。均采用 4 个工作进程、种子 20261207、伪随机、不提前停止、平均风速 3 m/s 和标准差 1 m/s。阵风标准差为逐例风速的 15%，相关时间 2 s，离散间隔 0.1 s。结果目录的 `timings.json` 包含散点图呈现且报告导出完成时的墙钟、计算时长、实际路径、有效落点数和输入指纹。抽样指纹只覆盖逐例抽样值及阵风种子，是否启用阵风另由项目配置和物理参数指纹核对。仅比较同一批次的两个开发版预设。样本共享且只有两种顺序，环境负载未隔离。两者的位置差衡量相互偏差。要计算各自相对独立高精度参考的误差，需分别与参考值对照。

### 实飞主指标

[预注册草案](../docs/FLIGHT_PREREGISTRATION.md)仍需在数据到手前确认。清单是 JSON 数组，每行包括 `record_id`、`configuration_id`、`lot_id` 和 `role`。分配可由 `tools.research.flight_score.roles` 生成。预测和实测文件分别是同一测试集的编号到离地最高点（米）的 JSON 对象。通过独立的盲法及质量核验后，可运行 `python -m tools.research.flight_score manifest.json predicted.json observed.json`。脚本拒绝重复编号、跨组批次和角色不一致的清单。
