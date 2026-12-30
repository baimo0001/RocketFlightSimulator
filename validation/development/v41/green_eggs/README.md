# Green Eggs 单次气压复核

**仿真峰高 100.569 m，原始记录的五点中值峰高 115.17 m，低估 14.601 m（12.68%）。** 峰高误差超过了事先列出的 10% 参考线。这次飞行只提供了气压记录。核对姿态、滚转、轴向比力、离轨速度和水平落点还需要相应的独立观测。本例与 [27 次 Raven 记录](../public/README.md)、[2 次六轴对照](../teensy/README.md)分开报告。

[公开项目](https://github.com/boulaetans/numericalrocketry/blob/136ab67cdce735584cd7a72533d190a8972436e5/README.md)已披露预测与实飞结果。本次先登记[方法和判据](protocol.md)、[文件摘要](sources.json)，再进行复算。一次历史记录加上两个单因素复算，共用同一实测峰高，只计一次飞行。

| 仿真 | 输入差异 | 峰高 / m | 仿真减实测 / m | 绝对百分差 |
|---|---|---:|---:|---:|
| 主值 | 等面积梯形，作者标注高程 532 m | 100.569 | −14.601 | 12.68% |
| 翼形敏感性 | 仅改为按原文件梢弦近似 | 100.839 | −14.331 | 12.44% |
| 高程敏感性 | 仅采用 ORK 文件中的 512 m | 100.525 | −14.645 | 12.72% |

[原始 ORK](https://github.com/boulaetans/numericalrocketry/blob/136ab67cdce735584cd7a72533d190a8972436e5/data/green_eggs_openrocket_design.ork)含自由形翼、内管和其他未支持组件，4.1 原生导入器拒绝直接导入。本次按登记方法重建兼容构型，用[作者的组件表](https://github.com/boulaetans/numericalrocketry/blob/136ab67cdce735584cd7a72533d190a8972436e5/src/numericalrocketry/rocket/rocket_config.py)的 19 项质量和产品分件惯量近似，读取同一仓库的商用 C11 曲线。无风竖直和 ISA 取自项目设定，实际风和当日推力未独立测得。在本工况下，两次调整输入引起的峰高变化均小于 0.3 m，远小于仿真峰高与实测峰高之差。三次均计算到落地，均提示检查有效导轨长度、离轨速度和大攻角时段。所有警告见[结果文件](results.json)。

## 为什么和作者标出的 115.67 m 不同

- [原始气压表](https://github.com/boulaetans/numericalrocketry/blob/136ab67cdce735584cd7a72533d190a8972436e5/data/green_eggs_real_flight_raw.csv)共有 1,005 条数据。去掉连续的 66 条完全重复记录后余 939 条，时钟严格递增，最大间隔 0.10 s。首帧相对高度已为 5.16 m，此时火箭已经离地。这里沿用机载高度零点。原始机载相对高度最大值 115.70 m，居中五帧中值的峰值 115.17 m。标量和向量两套计算的峰值和对应时刻一致。
- 用原压力转换高度，减去由机载绝对高度与相对高度之差得到的中位零点 507.50 m，五帧峰值为 115.260 m。若用记录末两秒作为地面参考，则为 117.806 m。落地处地面与发射点高度可能不同，末段也可能受到仪器移动影响，后一项仅说明零点选择的影响。
- [作者的修正说明](https://github.com/boulaetans/numericalrocketry/blob/136ab67cdce735584cd7a72533d190a8972436e5/data/derive_real_flight_csv.py)指出起飞初段由后续数据补出。[修正表](https://github.com/boulaetans/numericalrocketry/blob/136ab67cdce735584cd7a72533d190a8972436e5/data/green_eggs_real_flight.csv)有 69 条合成行与 841 条记录行，交界处时间 0.68 s 出现两次。只保留记录行后时钟严格递增，压力逐行匹配原表去重后的前 841 行。修正表的单点最大值为 115.67 m，与作者公布值一致。按同一五帧方法得到 115.14 m。这几种读数都来自同一传感器。
- 机载五帧峰时为原始时钟 4.36 s，修正表对应时钟为 5.66 s，仿真为点火后 4.724 s。原始记录没有可用的起飞前静止段，缺少独立对时依据，因此不报告峰时误差。

## 复核方式

以下命令在源码根目录运行。只看摘要用第一行。完整复算会读取七份固定版本的公开资料，按 SHA-256 校验，不执行外部代码。缓存可放在项目外。文件已齐时可去掉 `--fetch`。将 `WORK` 设为新目录，输出路径不得已有同名结果。

~~~sh
python -m validation.development.v41.green_eggs.summary
WORK="$(mktemp -d)"
python -m validation.development.v41.green_eggs.compare "$WORK/raw" "$WORK/native.json" --fetch
NEBULA_PURE_PYTHON=1 python -m validation.development.v41.green_eggs.compare "$WORK/raw" "$WORK/pure.json"
cmp "$WORK/native.json" "$WORK/pure.json"
~~~

首轮使用已构建的加速扩展时，终端应显示 `compiled`，次轮显示 `python`。本机 Apple Silicon、Python 3.12.11 两轮三种设定的指标 JSON 逐字节相同。摘要检查只能核对归档算术和来源标识，重新计算峰高仍需原始文件。
