# 导入 OpenRocket 项目与离线对照

[文档首页](README.md) · [模型兼容性](V2_MODELS.md) · [六项指标](#离线对照与复现) · [已知伞降时差](GUST_EXTERNAL.md)

应用可直接读取 `.ork` 及其已保存的仿真时序，日常导入和对照无需安装 Java 或 OpenRocket。导入时先核对兼容性报告，再决定能否比较结果。

## 在桌面上对照一次

1. 在 **文件 → 导入 OpenRocket 项目** 选择 `.ork`，有多个仿真配置时选取目标配置。保留原文件，用新 JSON 保存转换后的项目。
2. 核对发动机型号、尺寸、质量和重心覆盖。缺少发动机时按提示选择匹配的 `.eng`。若有拒绝项，先按下表逐一核对部件。遗漏部件会改变原构型。
3. 逐项检查近似项。构型和飞行时序是两类数据。导入构型后，请再检查原文件中是否保存了可比较的时序。做离线对照还需要源软件保存的计算数据。
4. 选择 **仿真 → ORK 一键离线对照**，查看高度叠图和残差。先比离轨速度、最高点和到顶时间，再比总时长、最大速度和落点距离。

**只想试一下**，可在源码目录使用[基准项目](../tests/fixtures/ork/baseline.ork)和[对应的合成发动机](../tests/fixtures/ork/baseline/NebulaFixture.eng)。完整命令在[复现步骤](#离线对照与复现)中。

## 支持的构型和字段

| 项目 | 当前处理 |
| --- | --- |
| 圆锥、全抛物线、半椭球头锥 | 直接映射 |
| 连续等径箭身、单组梯形尾翼 | 直接映射，不支持自旋安装角 |
| 质量、重心 | 要求显式覆盖值。支持级/组件及同时覆盖子组件的质量和重心 |
| 横向惯量 | 按覆盖质量及几何作细圆筒近似，并报告 |
| 用户 ENG、发动机延时 | 载入曲线与质量，按总冲比例消耗质量并报告 |
| 最高点、发动机延时、下降高度触发的伞 | 由 Cd 和直径计算 CdA，采用源文件瞬时展开。首伞/主伞分别映射 |
| Ogive、Haack、幂级数、部分抛物线 | 拒绝，导入时不做等效头锥 |
| 椭圆/自由形尾翼、导向管/导轨按钮、收缩段 | 拒绝，导入时不做静默近似 |
| 多级、并联、助推器、吊舱、重复组件阵列 | 拒绝 |
| 材料密度重算、缺少质量/重心覆盖 | 拒绝，留待完整导入器支持 |
| 非零点火延时、非零高度触发延时、Cd 覆盖、非 ISA 大气 | 拒绝 |

本程序可以直接建立收缩段，当前导入器尚未映射该字段。报告列出已映射、近似、丢弃、拒绝和待提供项目。覆盖评分按直接映射 1、近似或丢弃 0.5、拒绝或待提供 0 计分。这项分数衡量字段覆盖程度，物理精度需另行验证。

## OpenRocket 23.09 字段和单位

按文件头识别 ZIP/XML，不依赖扩展名。ZIP 须含唯一`rocket.ork`，不向磁盘解压。限制输入及总解压量 24 MiB、128 个压缩成员、256 个组件、100000 个时序点，defusedxml 禁止 DTD、实体和外部引用。

| 含义 | 实际字段与单位 |
| --- | --- |
| 头锥 | `nosecone/shape=conical/parabolic/ellipsoid`，全抛物线`shapeparameter=1`。`length/aftradius`为 m |
| 尾翼 | `fincount/rootchord/tipchord/height/sweeplength/thickness/crosssection`，尺寸为 m |
| 轴向位置 | `axialoffset method`，兼容旧`position type`。覆盖 CG 相对于组件前端 |
| 质量/CG 覆盖 | `overridemass/overridecg/overridesubcomponentsmass/overridesubcomponentscg`，kg/m |
| 发动机 | `motormount/motor[@configid]`中的厂商、型号、尺寸、digest 和 delay，没有推力时序 |
| 回收 | `deployevent/deployaltitude/deploydelay/cd/diameter`。优先采用所选配置的`deploymentconfiguration` |
| 发射条件 | `launchrodlength`为 m，`launchrodangle/launchroddirection`为度。5° 倾角、30° 方位的实际导轨轨迹已核对 |
| 参考摘要 | `flightdata`属性`maxaltitude/timetoapogee/maxvelocity/launchrodvelocity/flighttime` |
| 时序 | `databranch/@types`与`datapoint`。中文列名用本机导出、英文名用 23.09 语言资源核对 |

23.09 舍入时序时间，重复时间保留最后状态。负时间、倒序、非有限高度和多分支拒绝。无落地事件时，飞行时间及落点距离为未取得。过期参考数据不用于离线对照，支持的构型仍可导入。

从本机`ExternalComponent.Finish`核对的九档粗糙度：

| finish 字段 | μm |
| --- | ---: |
| rough | 500 |
| roughunfinished | 250 |
| unfinished | 150 |
| normal | 60 |
| smooth | 20 |
| optimum | 5 |
| polished | 2 |
| finishpolished | 0.5 |
| mirror | 0 |

组件表面处理不同时，单一粗糙度模型取最大值并报告近似。首个参考点的质量和 CG 与导入值比较，超过 1% 记为近似，超过 2% 明确要求复核。材料和外观不用于导入时的质量重算。

## 发动机、环境和回收

多个保存配置可在导入时选择，命令行可用`--ork-simulation N`选择从 1 开始的序号。

界面和命令行会搜索 `~/Documents/RocketFlightSimulator/motors/*.eng`、旧目录 `~/Documents/NebulaRocket/motors/*.eng` 和 ORK 所在目录，按厂商、型号、直径和长度匹配。缺少或有多个候选时让用户选择。不同型号/尺寸拒绝。保留源 digest，但不声称已复现其校验算法。没有分发 ThrustCurve 发动机库，夹具只用本项目合成推力。

导轨长度、倾角和方位取所选配置。对照用均匀风、风廓线指数 0。湍流强度映射为 OU 阵风σ/均值，相关时间用项目默认值并报告近似。23.09 样本未保存风向，导入取 0° 来向并说明，落点只比较距离。本程序采用自身的 B 档、阻尼和 ISA 实现，逐点结果可能与参考引擎存在差异。

伞 CdA 为`cd × π × diameter²/4`。两伞按触发顺序排列，主伞打开后保留首伞。不支持的触发组合拒绝。延时弹射从燃尽加发动机延时计算，再叠加开伞延时。

## 离线对照与复现

比较最高点、到顶时间、最大速度、离轨速度、完整飞行时间和落点距离。高度 RMSE 在共同时间区间用等间距网格计算，避免可变步长的权重偏差。导出高度叠图和残差图、指标 CSV、叠图 CSV、完整 JSON 及兼容性报告。落点相对差分母至少取 1 m，防止近零距离放大比例。

```sh
python app.py --import-ork tests/fixtures/ork/baseline.ork --ork-engine tests/fixtures/ork/baseline/NebulaFixture.eng --compare-ork --export validation/ork-offline
python -m unittest discover -s tests -p test_ork.py -v
```

用上面同一份基准文件复算，`metrics.csv` 中本程序最高点约 224.700 m，文件记录为 225.329 m。`difference` 约为 −0.629 m，方向为本程序减记录值。`relative_difference` 保存比值，转百分比时需乘 100。`overlay.csv` 是对齐后的数据，`comparison.png` 保存图形，完整结果见 `comparison.json` 和 `report.html`。这组数字只用于核对导入流程。

## 开发者复建基准

CI 固定 9 个由 OpenRocket 23.09 原生求解器生成并保存时序的夹具，含一个纯 XML、八个 ZIP、三种头锥、长短头锥、3/4 片尾翼、长导轨、倾斜导轨及被拒绝的收缩段。[清单与哈希](../tests/fixtures/ork/manifest.json)和[离线基线](../tests/fixtures/ork/baseline-comparison.json)在 CI 校验，不调用 Java、不下载发动机库、不自动改写预期值。

原 15 种构型已全部生成 ORK 并检查：12 种可导入，`two_lugs/tail_contraction/middle_contraction`拒绝。另增加倾斜导轨样本，见[16组迁移报告](validation/ork-coverage.json)。完整文件可由开发脚本重建，CI 保持 9 个代表夹具。原在线脚本继续只作开发工具，OpenRocket/JDK 不进入安装包。

```sh
python -m tools.build_ork_fixtures --all --java /path/to/java --jar /path/to/OpenRocket.jar --compiler /path/to/ecj.jar --projects validation/configuration-matrix --output validation/ork-fixtures
python -m tools.validate_ork_fixtures --fixtures validation/ork-fixtures --output validation/ork-coverage.json
```

生成器使用原生 OpenRocket 气动与质量模型，不调用旧对照中的自定义物理监听器。UUID、计算耗时等字段会随重新导出改变。哈希锁定已提交夹具，不要求不同机器重新生成字节相同的文件。
