# 工具入口

从仓库根目录运行，使用与应用相同的 Python 3.12 环境。安装依赖后可执行 `python tools/build_native.py build_ext --inplace` 生成可选扩展。下列各命令接受 `--help` 查看参数，审计命令只读已有证据。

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

输入是一份标准模型项目、带风场与高度时序的 T2 卡和独立的先验文件。项目推力曲线的发动机应与卡片相同，工具只核对先验与卡片中的 `motor` 文本。时间从模型点火时刻起算，高度相对发射点。拟合窗须事先选定，并检查时钟、基线、单位和饱和段。卡片风速转换为东、北分量后按高度插值，阵风关闭。验证集不能用于拟合。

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
- `posterior.json` 提供接受率、经典分链 R̂、边际分位数、最大似然和剖面。剖面固定一个参数，在其最大似然估计附近正负两个先验标准差内逐点重新拟合另外两个参数，目标函数不含先验。若出现明显负的 Δχ²，需检查局部极小值。平坦或未闭合的剖面不能证明可辨识。分链 R̂ 只是一项诊断，还要检查链图、有效样本量和独立数据检验。
- `--fixed` 仅对编译扩展支持的标准 B 档开放。先用短链检查流程，不能引用短链结果做标定。该入口不改动界面中的原单参数标定。

## 散布研究

```sh
python -m tools.research.dispersion_effects project.json effects.json --config mc.json --n 1024 --seed 321
python -m tools.research.dispersion_effects project.json rare.json --config mc.json --n 4096 --zone 0 --shifts '{"wind_speed_m_s":2}'
```

`mc.json` 是散布配置对象。研究模式使用所有数值落点。任一试验缺失落点时整批报错，避免删除行后破坏配对。默认采用项目求解器，可显式选择 `--fixed`。零方差输入不计入维数，阵风序列、随机阻尼和高度残差各作为一个随机输入组。

- 无 `--shifts` 时使用加扰 Sobol 设计和 Jansen 方差估计。两张独立坐标块和逐列交换块共需 (d + 2)N 次仿真，20 维、N = 1,024 时为 22,528 次。输出东、北及离发射点距离的一阶和总效应。有限样本的估计允许越过 [0, 1]，零方差输出记为空。多次更换扰动种子后再比较排序。
- 有 `--shifts` 时使用独立的重要性采样。针对预先选定的圆形区域，原标准正态和均值平移后的正态各占一半。平移量为逆分布变换前的标准差单位，方向需预先选择，`--zone` 从 0 开始。按目标密度与混合密度之比加权，再除以全部试验次数。输出估计、标准误、平均权重、有效样本量和提议分布命中数。未命中时标准误留空，不能解释为概率为零。不要把提议分布命中频率直接当作区域概率。
