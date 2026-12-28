# 第一批台架与实飞资料登记

[使用手册](../../docs/README.md) · [逐次 GPS 核对](../gps_validation/README.md) · [预注册原文](../../docs/FLIGHT_PREREGISTRATION.md)

**当前为空表。** 本目录用于整理[独立实飞方案](../../docs/FLIGHT_PREREGISTRATION.md)要求的资料。复制到私有目录填写。不要把真实记录提交到仓库。此处不存最高点、轨迹、实际开伞时刻或落点。

## 先用空表检查环境

```sh
python -m tools.research.flight_registry examples/flight_registry/registration.csv
```

空表的输出为 `records=0`、`groups=0`、`missing=60`、`complete=false`。这说明只读取了模板。实际登记请复制 [bench.csv](bench.csv)、[inputs.csv](inputs.csv) 和 [registration.csv](registration.csv)，保持表头与列顺序不变。

## 分开登记输入与观测

1. 在 `bench.csv` 登记同批次独立台架记录、单位、时间基准、校准和数据质量。对未修改的原始记录计算 SHA-256。保留原文件和处理程序，未知项留空。
2. 在 `inputs.csv` 登记预测前可用的项目、风场及实测输入。使用匿名飞行编号关联。独立保管人另存原始传感器文件、观测数据卡及其指纹，预测方只接触允许的输入。
3. 每次飞行在 `registration.csv` 中登记一行，依次填匿名飞行编号、构型组、箭体、发动机批次、同批台架原始文件 SHA-256。批次号对应 T2 卡的 `batch_id`。同一箭体、同一发动机批次或同一台架文件对应的记录必须放在同一组。组内可以重复使用同一台架记录。
4. 在源码根目录核对清单。下面假设私有工作副本在已忽略的 `outputs/flight-registry`。保管人确认此前未接触测试观测、完成去重和权限核验后，按方案封存清单、源码版本、运行环境及时间记录。

```sh
python -m tools.research.flight_registry outputs/flight-registry/registration.csv
python -m tools.research.flight_registry outputs/flight-registry/registration.csv --manifest outputs/flight-registry/manifest.json
```

第一条命令可随时运行。第二条只在 15 个构型组、每组 4 次全部登记后生成新文件，拒绝覆盖。按预注册种子分出 20 次训练和 40 次检验，可直接供 `tools.research.flight_score` 读取。不得根据角色分配重命名、调换构型。未满时保留原登记与缺失原因。

脚本只读五列登记表，核对格式、编号、分组与数量。它不读取台架文件，不核验测量质量、授权或盲法。完整封存和揭盲仍由独立保管人执行。计分流程和实测判定单独报告。

## 分两次封存（草案工具）

尚未确认预注册方案，也未指定独立保管人。现在可以整理空表和检查编号。下面的封存流程仅供演练和未来核验，不会登记到任何外部系统。请将私有工作目录置于应用、源码和发行包以外。只提供允许预测方接触的材料。观测和揭盲记录由保管人在另一处保存。

以下命令中的 `PRIVATE` 是私有工作目录的路径，`INPUT_RECEIPT` 和 `PREDICTION_RECEIPT` 分别来自两次封存的独立回执。命令使用 POSIX shell 的变量写法，请在各步骤完成后设置对应变量。

1. 保留三份完整 CSV 和由登记表生成的 `manifest.json`。为每份台架原始文件、输入项目和事前测风文件保留字节完全相同的副本，命名为 `raw/<小写 SHA-256>`，不带后缀。相同文件只存一份。表头与模板一致，缺项须先处理，切勿为通过检查编造数值。
2. 用 `inputs` 核对编号、角色、批次和全部引用文件，写入 `inputs.lock.json`。让独立保管人另存打印出的 64 位指纹及可信时间记录。保留源码、依赖和预处理脚本副本。若封存单中的 `source_modified` 为真，仅凭提交号无法复原工作区。
3. 在揭盲前准备三个 JSON 对象，键为匿名飞行编号。训练组 `factors.json` 只含 20 个训练倍率，测试组 `predicted.json` 和 `unscaled.json` 各含相同 40 个编号对应的预测离地最高点，单位为 m。用 `predictions` 复核输入指纹并生成 `predictions.lock.json`，同样独立保存新指纹。任一封存单存在时拒绝覆盖。
4. 逐项复核时从保管人取得原指纹。若校验不符，保留原件并暂停，不重新生成指纹代替原件。脚本不读取测试观测，不检查原始文件语义、数据质量、预测如何生成或保管人独立性，也不提供加密或独立时间证明。

```sh
python -m tools.research.flight_seal inputs "$PRIVATE"
python -m tools.research.flight_seal verify-inputs "$PRIVATE" --receipt "$INPUT_RECEIPT"
python -m tools.research.flight_seal predictions "$PRIVATE" --receipt "$INPUT_RECEIPT"
python -m tools.research.flight_seal verify-predictions "$PRIVATE" --receipt "$PREDICTION_RECEIPT"
```
