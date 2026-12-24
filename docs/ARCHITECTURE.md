# 共享内核与模型接口

[文档首页](README.md) · [模型](MODELS.md) · [三维飞行](THREE_DIMENSIONAL_FLIGHT.md) · [开发检查](DEVELOPMENT.md)

[`integrate_flight`](../rocket/kernel.py) 负责导轨约束、三维平动和箭轴姿态、已知时刻切段、事件定位、回收切换和落地。[`dynamics.py`](../rocket/dynamics.py) 计算单个状态的力和力矩。`dispersion.py` / `montecarlo.py` 负责抽样、并行、统计和停止判断。标准模型的普通仿真与散布共用同一内核，紧凑输出省去绘图采样。旧版复现模式保留专用路径。

## 从输入追踪到报告

| 要核对的问题 | 入口 | 输出 |
| --- | --- | --- |
| 同一文件为何会补入新字段 | [项目迁移与校验](../rocket/project.py) | 补齐后的项目和校验错误 |
| 单次运行如何组织 | [运行管线](../rocket/pipeline.py) → [报告](../rocket/report.py) | 输入快照、发动机、分析和飞行时序 |
| 档位何时覆盖项目 | [散布配置](../rocket/dispersion.py) → [预设](../rocket/numerics.py) | 本次计算的容差和步长限制 |
| 为何未走预期编译路径 | [编译资格](../rocket/accelerator.py) → [固定网格](../rocket/fixed.py) | 逐次求解器、实际路径和回退记录 |
| 哪些行进入统计 | [散布统计](../rocket/dispersion_stats.py) → [导出](../rocket/dispersion_report.py) | 逐次表、分层摘要和图形 |

## 物理模型接口

```mermaid
flowchart LR
  A[普通仿真 / run_project] --> K[共享 ENU 平动与箭轴内核]
  B[落点散布 / 工作进程] --> K
  K --> M[FlightModels]
  M --> P[大气 at: 高度到密度/温度/声速]
  M --> W[风 velocity: 时间/位置到 ENU 风速]
  M --> D[气动 coeffs: Mach/Re/攻角到轴向系数、法向梯度、压心]
  M --> R[回收: 触发条件与阻力面积]
  M --> J[质量: 时间到质量、重心、横向惯量、质量流率]
```

接口在 `rocket/models.py` 定义。实现为 `StandardAtmosphere`、`ConstantWind` / `ProfileWind`、`ConstantDrag` / `GeometryDrag`、`MassModel`、`RecoverySystem`。旧 `coefficients` 和 `InstantParachute` 注入接口仍能使用。大气、风、回收与质量提供器不保存某次积分的可变状态，开伞记录由内核独立持有。

坐标、方程、状态机、A/B 定义和当前适用边界见 [三维内核说明](THREE_DIMENSIONAL_FLIGHT.md)。A 按相对气流方向近似对齐，受速度权重和转速上限约束。B 以轴向量和横向角速度积分，使用分组件线性气动阻尼和喷流阻尼。回收后切为点质量。风表插值和预先生成的 OU 实现不随 RHS 调用顺序改变。

`run_project(project, models=FlightModels(...))` 可替换单次运行的提供器。`run_dispersion(..., models_factory=factory)` 可替换工作进程中的模型。工厂接收项目与本次试验的环境，必须是可由 spawn 序列化的顶层函数。外部提供器不会作为 JSON 写入报告，带外部模型的结果也不会把旧标定标为当前模型的验证。

全局倍率 `body.drag_scale` 由内核统一应用：

`C_A_effective = k * C_A_model(Mach, Reynolds, alpha, powered)`

它仅缩放轴向阻力分量，不缩放法向力梯度、压心或降落伞 CdA。标定与具体模型分离，原始数据可复用。更换气动、姿态或风场后应重新拟合 k。`drag_scale_std` 可保存标定标准差，散布换算为相对 k 的倍率标准差。

## 基准与兼容性

`tests/fixtures/legacy_v1_3_0_matrix.json` 来自未修改的 v1.3.0（提交 `04f5e4e`），包含原有 16 组工况的两套积分设置、输入、关键指标和事件。`openrocket_23_09_six_cases.json` 保留六组同 Cd 对照、原生气动对照和上升段轨迹，以及独立引擎 JAR 的 SHA-256。

`test_legacy_snapshots.py` 在每次回归中比较状态、事件顺序、事件数值、峰值及发动机指标。主指标相对容差为 1e-4，近零项另有绝对容差。六组同 Cd 独立引擎比较上限为 0.1%。不需要安装 OpenRocket 即可运行这些固定基准。重新运行独立引擎的方法见 [验证说明](VALIDATION.md)。

从 1.6.0 起保存为 `schema_version: 3`。schema 1 缺失的字段补成固定箭轴、固定重力、零风和瞬时单伞。schema 1 和 2 均补入圆锥、无收缩段的几何默认值。旧文件迁移和新建项目使用不同的默认逻辑。见[构型兼容范围](CONFIGURATIONS.md)。

桌面新建项目采用标准 B、随高度变化的重力、幂律风场和渐进单伞。单次用快速 LSODA，散布未指定档位时用固定网格。散布设置放在 `montecarlo`，默认最多 2,000 次，自动停止至少需要 1,000 个有效落点。命令行选项与保存设置的合并规则见[档位优先级](CLI.md#档位如何生效)。
