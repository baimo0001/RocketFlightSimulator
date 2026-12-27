# RocketFlightSimulator 使用手册

**[4.0.0 扩展模型指南](releases/v4.0.0.md)**　六自由度、离线地形、多级动力、分段统计和配对比较的操作与限制。

**适用版本 4.0.0**　[安装与自检](INSTALL.md) · [第一次仿真](USAGE.md) · [命令行](CLI.md) · [版本说明](releases/v4.0.0.md)

第一次打开应用，保留启动参数，点击 **运行仿真**。在 **飞行仿真 → 结果与曲线** 中找到最高点，再导出 `events.csv`。如果想核对自己的火箭，先选择与你手头数据相符的路径。

## 从手头的资料开始

| 已有资料 | 建议顺序 | 最后看什么 |
| --- | --- | --- |
| 回收机构与触发参数 | [上升开伞与分离回收](SEPARATION.md) → 反算触发高度 | 各段最高点、开伞冲击与落点 |
| 首飞气压与加速度日志 | [六面标定](SEPARATION.md#导入六面标定数据) → [首飞记录](SEPARATION.md#导入最高点开伞的首飞记录) → [联合标定](SEPARATION.md#联合标定时间补偿) | 传感器残差、最高点散布与定时兜底 |
| 只有设计尺寸和质量 | [构型](CONFIGURATIONS.md) → [编辑项目](USAGE.md#建立自己的项目) → [阻力模型](AERODYNAMICS.md) | 总质量、重心、压心和阻力分量 |
| 有风场或参数误差 | [检查条件](VALIDITY.md) → [运行散布](MONTE_CARLO.md) → [比较档位](CLI.md#档位如何生效) | 全部数值落点、范围外样本、椭圆与回退 |
| 有推力及高度计 CSV | [演练一遍](../examples/end_to_end/README.md) → [对齐与标定](CALIBRATION.md) | 实测叠图、倍率 k 和留出飞行的残差 |
| 有 OpenRocket 文件 | [支持范围与导入](ORK_IMPORT.md) → [选择模型](V2_MODELS.md) | 近似项、拒绝项、六项指标和高度残差 |
| 有实飞或 GPS 记录 | [匿名数据卡](FLIGHT_CARD.md) → [预测封存与核对](../examples/gps_validation/README.md) | 已确认落点、未确认记录和各项统计分母 |
| 有旧版项目或报告 | [迁移步骤](V2_MODELS.md) → [版本差异](releases/README.md) → [本机复算](V2_DISTRIBUTION.md) | 物理模型、数值档位、种子及回收方式 |

## 容易混淆的设置

| 名称 | 改变什么 | 4.0.0 的选择 |
| --- | --- | --- |
| 物理模型 | 气动、阻尼和部分回收处理 | 新建采用标准模型。兼容和 1.6 复现模式用于对照。 |
| 箭轴姿态 | 箭轴怎样随时间转动 | 标准 B 档默认五自由度，可选六自由度。A 档仅作预估。 |
| 数值档位 | 如何积分和控制步长 | 桌面新建的单次仿真用快速档。散布没有指定或保存档位时用固定网格。 |
| 抽样方式 | 如何生成一批扰动参数 | 默认伪随机。加扰 Sobol 另有样本数和统计限制。 |

固定网格只适用于编译版内置标准 B 的基础模型。开启六自由度、地形或多级动力时会回退到 LSODA。请用实际输出的 `solver_id` 与 `fixed_fallback` 核对计算路径。一次计算使用更小步长，也无法补齐缺失的实测输入。

## 按问题深入

- **如何读图？**　[界面、预览与字号](UI.md) · [报告文件对照](USAGE.md#从报告找数据) · [落点坐标、椭圆和概率](MONTE_CARLO.md#坐标椭圆和概率)
- **模型怎么算？**　[假设和单位](MODELS.md) · [三维姿态、风和事件](THREE_DIMENSIONAL_FLIGHT.md) · [外部模型接口](ARCHITECTURE.md)
- **实飞差距有多大？**　[公开记录复算](V31_VALIDATION.md#公开飞行复算) · [NDRT 原始信号](NDRT_RECOVERY.md) → [展开过程](NDRT_OPENING.md) → [高度计响应与留出段](NDRT_RESPONSE.md)
- **如何区分证据？**　[研究资料索引](RESEARCH.md) · [验证方法与基准](VALIDATION.md) · [3.1.0 放行标准](V31_RELEASE_CRITERIA.md) · [验收结果](V31_VALIDATION.md)
- **如何参与验证？**　[独立实飞预注册草案](FLIGHT_PREREGISTRATION.md) · [台架与实飞登记](../examples/flight_registry/README.md) · [开发指南](DEVELOPMENT.md) · [研究工具](../tools/README.md)

## 使用和分享

GitHub 上的手册会持续修订。已下载的桌面包保留发布时的说明。离线副本中的截图、部分研究档案和源码链接需联网打开。

项目可能包含原始标定曲线，散布报告可能包含经纬度。上传公开 Issue 前先在副本中删除个人信息、精确位置和未获授权的数据。盲测观测资料由独立保管人保存。

[版本沿革](../CHANGELOG.md) · [许可](../LICENSE) · [第三方资料](../THIRD_PARTY_NOTICES.md)
