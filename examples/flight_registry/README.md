# 第一批台架与实飞资料登记

**当前为空表。** 本目录用于整理[独立实飞方案](../../docs/FLIGHT_PREREGISTRATION.md)要求的资料。复制到私有目录填写。不要把真实记录提交到仓库。此处不存最高点、轨迹、实际开伞时刻或落点。

1. 在 `bench.csv` 登记同批次独立台架记录、单位、时间基准、校准和数据质量。对未修改的原始记录计算 SHA-256。保留原文件和处理程序，未知项留空。
2. 在 `inputs.csv` 登记预测前可用的项目、风场及实测输入。使用匿名飞行编号关联。独立保管人另存原始传感器文件、观测数据卡及其指纹，预测方只接触允许的输入。
3. 每次飞行在 `registration.csv` 中登记一行，依次填匿名飞行编号、构型组、箭体、发动机批次、同批台架原始文件 SHA-256。批次号对应 T2 卡的 `batch_id`。同一箭体、发动机批次或台架文件不能跨组。组内可以重复使用同一台架记录。
4. 在源码根目录核对清单。下面假设私有工作副本在已忽略的 `outputs/flight-registry`。保管人确认此前未接触测试观测、完成去重和权限核验后，按方案封存清单、源码版本、运行环境及时间记录。

```sh
python -m tools.research.flight_registry outputs/flight-registry/registration.csv
python -m tools.research.flight_registry outputs/flight-registry/registration.csv --manifest outputs/flight-registry/manifest.json
```

第一条命令可随时运行。第二条只在 15 个构型组、每组 4 次全部登记后生成新文件，拒绝覆盖。按预注册种子分出 20 次训练和 40 次检验，可直接供 `tools.research.flight_score` 读取。不得根据角色分配重命名、调换构型。未满时保留原登记与缺失原因。

脚本只读五列登记表，核对格式、编号、分组与数量。它不读取台架文件，不核验测量质量、授权或盲法。完整封存和揭盲仍由独立保管人执行。计分流程和实测判定单独报告。
