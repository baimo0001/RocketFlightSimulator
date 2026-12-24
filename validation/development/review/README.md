# 开发复核数据

[研究索引](../../../docs/RESEARCH.md) · [配对复核报告](../../../docs/KERNEL_REVIEW.md) · [重放工具](../../../tools/README.md)

本目录记录早期开发复核。核对 3.1.0 时请转到[对应批次](../v31/)和[放行结果](../../../docs/V31_VALIDATION.md)，不要合并不同阶段的样本数。

[结论与限制](../../../docs/KERNEL_REVIEW.md) · [判定规则](../../../docs/REVIEW_PROTOCOL.md) · [生成与复算命令](../../../tools/README.md) · [原始测量](../measurements.json)

在仓库根目录运行下面两条命令即可重算统计表，无需重新积分。第一条读取两轮原生运行器的压缩包，在临时目录逐例核对固定网格、同构建重复、跨平台及与原 90 例重叠的数据。第二条复核本机和 Linux 配对、压力测试、计时和抽样。归档能复算与数值验收分别判断。两轮兼容模式配对均存在超限，未更改历史结论。

```sh
python -m tools.research.review_platforms
python -m tools.research.review_tables
```

## 来源与记录单位

| 文件 | 数据内容 |
|---|---|
| [platforms/initial](platforms/initial/) 和 [first-paired.json](platforms/first-paired.json) | [4afbaef 首次原生矩阵](https://github.com/baimo0001/RocketFlightSimulator/actions/runs/50517721753)的三个原始作业压缩包和配对结果 |
| [platforms](platforms/) 中的三个 parity 压缩包 | [8791cf3 扩展矩阵](https://github.com/baimo0001/RocketFlightSimulator/actions/runs/50518798954)的原生作业。每包包含 fixed.json、compat600.json、两套千例 CSV 与重复运行、同平台判定、单次计时 |
| [paired.json](paired.json) 和 [compatibility.json](compatibility.json) | 扩展矩阵的原 90 例门槛、600 例及新增 510 例的三对平台比较。时间为秒，水平差为米。固定网格的单独汇总使用毫米和毫秒 |
| [matrix.json.gz](matrix.json.gz) 和 [wind.json.gz](wind.json.gz) | 本机同一构型下的求解档位、路径、事件、诊断和标志。matrix 为千构型的三次配对求解，wind 为默认几何千组风场的两次配对求解。索引从 0 开始，截断没有落点 |
| [mesh.json.gz](mesh.json.gz) 和 [exposure.json.gz](exposure.json.gz) | 本机 160 例固定网格、五例状态与事件收敛记录，另以 LSODA 比较其中 20 个负裕度工况的非零暴露 |
| [platforms/linux-diagnostics.summary.json](platforms/linux-diagnostics.summary.json) 同目录的 linux 文件 | 扩展矩阵的 Linux 准确性作业。保留多构型、单一几何和网格比较的逐例数据及独立编译对照判定 |
| [outliers.json](outliers.json)、[descent_entries.json](descent_entries.json) 和 [descent.json](descent.json) | 事后边界探针、原 90 例入口及伞降步长回放。入口依次为时刻、东/北/上位置和对应速度，端点为东、北、时刻，均使用 SI 单位 |
| [dispersion.json](dispersion.json) 和 [charts.json.gz](charts.json.gz) | 27 次千例全流程记录及首张图的逐阶段时间线。原始时长为秒，图形汇总为毫秒。应用版本字符串相同，靠 engine、preset 和路径区分被测构建 |
| [historical.summary.json](historical.summary.json)、[sampling.json.gz](sampling.json.gz) 和 [sampling.summary.json](sampling.summary.json) | 旧 20 种子复核与 [74f0352 新实验](https://github.com/baimo0001/RocketFlightSimulator/actions/runs/50518291669)。200 行方法与种子组合记录有序前缀统计量及实际求解器，不保存 409,600 条轨迹。RSD 和比值均为无量纲小数 |

以 `.json.gz` 结尾的文件是 UTF-8 JSON 的 gzip 压缩副本。可用 `json.load(gzip.open(path, "rt", encoding="utf-8"))` 读取。普通配对数据为数组，网格数据包含 `rows`、`groups` 和 `convergence`。相应 `.summary.json` 中，`worst` 是最大绝对差所在的原始试验号。两端均无定义的诊断量不计入分母。第一个最大值用于打破平局。
