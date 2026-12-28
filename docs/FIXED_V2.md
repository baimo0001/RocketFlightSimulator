# 标准 B 固定网格第二版

[文档首页](README.md) · [第二版协议](FIXED_V2_PROTOCOL.md) · [事件与收敛](FIXED_V2_CONVERGENCE.md) · [全量对照](V31_VALIDATION.md#310-全量数值验收)

2026 年 12 月 20 日，开发分支。这次试验和 3.0 正式版采用手动选档。3.1.0 正式版的批量默认值见[散布说明](MONTE_CARLO.md)。兼容模式的固定网格试验到此结束，旧协议的失败记录继续公开。本页保留第二版试验记录。

**相对独立步进的自适应 DOP853，旧 120 例最大水平差约 0.00804 mm，新 300 例约 0.00673 mm。** 新样本三平台两两最大水平差约 1.434×10⁻⁹ mm。旧组对自适应参考的比较是事后追加的 Apple Silicon 测量。它与下表跨平台相对固定网格基线的比较使用不同参照。纳米级差分的探索性阶不参与准入。

## 使用方法

在单次仿真的“数值求解”里点“固定网格”，或在散布窗口将“数值档位”设为 `fixed`。命令行示例使用同一个入口。

```sh
python tools/build_native.py build_ext --inplace
python app.py --preset fixed --run --export outputs/fixed-flight
python app.py --preset fixed --monte-carlo 1000 --seed 20261207 --workers 4 --export outputs/fixed-dispersion
```

- 只有当前编译扩展可处理的标准 B 内置模型使用固定网格。兼容模式回退 LSODA，符合原条件的完全开伞段继续用 `descent23`。A 档、旧版、缺少扩展、外部提供器或不支持的输入也回退 LSODA。研究工具的强制选项 `fixed_mesh=True` 仍会报错，防止把回退结果计入固定网格试验。
- `fixed` 采用与 fast 相同的姿态上限 0.02 s。固定积分不按相对容差调步。缺少编译扩展等原因导致一开始就不适用时，按档位设置回退，相对容差为 10⁻⁵。从 3.0 起，开伞后步长检查超限或计算出现非有限值时，会丢弃整条固定轨迹，用相对容差 10⁻¹¹、绝对容差 10⁻¹²、最大步长 0.002 s 的 LSODA 从点火重算。项目保存实际请求，改选快速或参考档可退出固定网格。
- 单次查看导出 JSON 中的 `flight`，散布查看逐次 JSON 或 CSV。`solver_id` 为实际求解器，`calc_path` 为求值后端，`fixed_fallback` 表示主动选择后未能使用。`state_dependent` 专指该固定网格依赖状态，包括事件重启。对其他积分器，步长是否依赖状态需检查各自的实现。false 这个标志只报告当前检查项的结果。`period_caps` 是周期上限预缩次数，`period_retries` 是重试次数，`friction_nodes` 仅计接受段中的摩擦切换节点。

散布默认执行[每 100 次抽 1 次的半步自检](MONTE_CARLO.md#固定网格半步自检)。实际配对、失败和回退分别计数。下文的历史计时在加入自检前完成。

保存文件时，固定网格写作 `solver.method = "LSODA"` 和 `solver.preset = "fixed"`。新版读取后恢复 `fixed-DOP853`，也能打开此前开发版直接保存的积分器名。2.0.0 使用 LSODA 和文件中原有的容差。

新版散布的四个扩展选项存放在同级 `montecarlo_options`。旧版忽略这些选项，沿用旧版抽样和项目积分设置，不支持 Sobol、独立散布档位及高度相关风扰动。需要复现这些选项时请用新版。单次导出中的 `project.json` 可重载，`result.json` 仍记录求解时配置和实际路径。

## 预先登记和实测

[范围修订和样本冻结 1075f3c](https://github.com/baimo0001/RocketFlightSimulator/commit/1075f3c830536f1b459c44d8972f628128ed2ef3)在新样本求解前完成。此前本地提交 `5b0deee` 与公开提交使用同一 Git 树。第 100 例、旧 120 例和外部对照均为已知项目。新 300 例使用 matrix 索引 303000 至 303299，全部启用阵风。额外的低裕度组不计入这 300 例。

[运行版本 3fccef9](https://github.com/baimo0001/RocketFlightSimulator/commit/3fccef97c9e09abbc5eeb8792e2d4001360790a7)的[三平台作业和 Linux 汇总](https://github.com/baimo0001/RocketFlightSimulator/actions/runs/50575894156)全部通过。下表取各平台相对[同一份 arm64 自适应参考](../validation/development/fixed_v2/adaptive.json)的结果，参考使用 DOP853，rtol 10⁻¹⁰、atol 10⁻¹²。该参考在开发工作树上生成，元数据中的 `commit` 为当时 HEAD 即协议提交。独立的是步进和事件求解，物理载荷与候选共用。原生作业均打印冻结哈希和实际版本。

| 原生平台 | 旧 120 例对第二版基线最大水平差 / mm | 新 300 例水平 P95 / mm | 最大水平差 / mm | 最大峰高差 / mm | 最大事件时差 / ms |
|---|---:|---:|---:|---:|---:|
| Windows x64 | 1.31×10⁻⁹ | 0.003223 | 0.006728 | 0.001363 | 0.000280 |
| Apple Silicon | 0 | 0.003223 | 0.006728 | 0.001363 | 0.000280 |
| Intel Mac | 1.73×10⁻⁹ | 0.003223 | 0.006728 | 0.001363 | 0.000280 |

新 300 例在每个平台均着地，事件顺序、标志集合和有效性判断均与参考一致。最差水平差在第 303127 例。300 例均曾按周期预缩，148 例插入摩擦节点，重试 0 例。不同平台逐例两两比较，最大水平差 1.434×10⁻⁹ mm。同机重跑的 300 行结果与原生 Apple Silicon 作业逐行相同。不同构建的末位可能存在差异。

三平台复用同一批构型。若将这些构型视为独立同分布的二项试验，零失败下单侧 95% 上限为 1−0.05^(1/300) ≈ 0.994%。生成器按索引交替设置物理条件，这项计算仅估算所需样本数的量级。其他输入和真实飞行的失败概率需要相应的独立样本。此次结果不触发默认切换。

## 原判定及其他对照

- [事件定位与摩擦节点](FIXED_V2_CONVERGENCE.md)说明第 100 例的消融结果、12 例低裕度组和旧 120 例的变化。第 100 例的四个变体在 h/4 对参考相差约 4.9 nm。新组的 7 个非单调序列仍保留，另见[参考容差与离地首格复核](REVIEW_21.md)。
- [带阵风的全流程计时](GUST_TIMING.md)中千次快速 LSODA 用时 91.806 s，两次固定网格分别为 42.715 和 12.482 s。两次固定网格落点逐一相同。负载差异较大，未据此确定稳定加速倍数。后续 9 组 ABBA 的 CPU 加速中位数为 7.49 倍，全流程为 6.76 倍。
- [分支解析求导](FREQUENCY_TANGENT.md)消除了第 224 和 473 例的数值尖峰。兼容模式仍走自适应路径。[兼容模式回归](https://github.com/baimo0001/RocketFlightSimulator/actions/runs/50575894052)复用原 600 个项目，三对平台最大水平差 0.03571 mm、终止时间差 0.002276 ms，1,800 对均未超 1 mm 或 1 ms。
- [OpenRocket 23.09 复核](GUST_EXTERNAL.md)的完整轨迹水平差通过原门槛。伞降时长仍未通过，部署后同状态回放也超限。此结果限制对兼容性的解释。没有新增实飞验证。
- 前两轮兼容网格的三个原生取数作业都成功。[第一轮](https://github.com/baimo0001/RocketFlightSimulator/actions/runs/50573614371/job/156051632052)在汇总时失败，[第二轮](https://github.com/baimo0001/RocketFlightSimulator/actions/runs/50573725075/job/156052719632)汇总通过。[历史限制和负面结果](MESH_FOLLOWUP.md)保留。复核 [486a3b7 的 Linux 回归](https://github.com/baimo0001/RocketFlightSimulator/actions/runs/50574258778/job/156052956495)和[本次内核的 Linux 回归](https://github.com/baimo0001/RocketFlightSimulator/actions/runs/50575894121/job/156058116890)，两次均为 316 项通过、16 项跳过。该计数尚未包含后续新增的专项测试。

## 离线复算

[八个原始工作流压缩包与 SHA-256 清单](../validation/development/fixed_v2/native/)包含每台机器的逐例结果和两份 Linux 汇总。第一条命令复核压缩包、两个版本的基线、原生平台、输入、求解器、全部事件和判定，并重新计算两两差异。第二条命令按原外部对照规则重算，保留原来的时差失败。

```sh
python -m tools.research.fixed_v2_review
python -m tools.research.gust_external
python -m pytest -q tests/test_fixed_preset.py tests/test_fixed_shooting.py tests/test_frequency_tangent.py tests/test_gust_external.py
```
