# 早期验证数据与图表

[研究索引](../RESEARCH.md) · [方法与复算命令](../VALIDATION.md) · [3.1.0 数据目录](../../validation/development/v31/)

这里保留了早期版本随文档提交的基准。每组先看方法、单位和分母，再下载 CSV 或 JSON。外部软件对照的差值只描述给定输入和引擎版本。

| 想核对的内容 | 阅读与下载 |
| --- | --- |
| 方程、守恒与独立平面求解 | [独立物理核验](independent-physics.json) · [三维飞行](three-dimensional-flight.json) |
| 15 种构型、90 次对照 | [矩阵解读](configuration-matrix.md) · [图](configuration-matrix.png) · [逐行 CSV](configuration-matrix.csv) · [输入与结果 JSON](configuration-matrix.json) |
| 1 m 导轨、8 m/s 定常风 | [原因分析](../SHORT_RAIL_DIAGNOSIS.md) · [曲线](short-rail-diagnosis.png) · [项目](short-rail-project.json) · [参考配置](short-rail-reference.properties) · [计算结果](short-rail-diagnosis.json) |
| 横流模型 | [诊断结果](crossflow-diagnosis.json) · [离轨后两秒图](crossflow-first-two-seconds.png) · [时序](crossflow-first-two-seconds.csv) · [力扫描](crossflow-force-sweep.csv) |
| 适用范围 | [包络 CSV](validity-envelope.csv) · [包络 JSON](validity-envelope.json) · [误报归因](../VALIDITY_ERROR_ANALYSIS.md) · [图](validity-error-analysis.png) · [分组表](validity-error-analysis.csv) · [统计](validity-error-analysis.json) |
| 导入与教程 | [ORK 字段覆盖](ork-coverage.json) · [旧示例摘要](public-example-summary.json) · [当前合成练习](../../examples/end_to_end/README.md) |
| 1.4.0 早期对照 | [六组 CSV](v1.4.0-openrocket.csv) · [逐例 JSON](v1.4.0-openrocket.json) · [合成标定](v1.4.0-synthetic.json) |

`configuration-matrix.md` 由[生成器](../../tools/render_configuration_matrix.py)从归档数据生成。复算时请输出到新目录，保留本目录快照以比较版本差异。
