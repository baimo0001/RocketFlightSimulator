# 用散布预测核对实飞 GPS 落点

[使用手册](../../docs/README.md) · [数据卡](../../docs/FLIGHT_CARD.md) · [计分工具](../../tools/research/gps_validation.py)

此目录只提供登记表头。用源码版在私有目录处理数据，原始文件、经纬度和真实编号不要提交到公开仓库。示例目录中的合成卡只用于测试。以下工具按每次飞行计分，可从一条记录开始，独立于[最高点标定的 60 次预注册草案](../../docs/FLIGHT_PREREGISTRATION.md)。

## 用一条合成记录演练

此例只演练文件格式，所有观测均为示例数字。实飞数据请另建私有目录，切勿混入演练。先按[源码安装说明](../../docs/INSTALL.md#从源码运行)准备环境。以下路径相对仓库根目录。

1. 创建 `outputs/gps/F001` 和 `outputs/gps/cards` 两个目录，前者存预测，后者存观测。
2. 运行下面的命令生成完整散布报告。把下面的两行 CSV 另存为 UTF-8 的 `outputs/gps/forecast.csv`。
3. 按下一节封存，复制终端输出的 64 位摘要。封存之后再创建示例卡，执行计分步骤。

```sh
python app.py --project examples/教学演示.json --monte-carlo 100 --seed 20261207 --workers 2 --export outputs/gps/F001
```

```csv
record_id,configuration_id,result_file
F001,C01,F001/result.json
```

## 揭盲前保存预测

1. 用飞行前可获得的构型、风场和测量误差生成散布。固定试验次数和随机种子，保留原始项目、输入来源、完整导出和运行版本。每次飞行使用一个匿名编号。同一构型的重复飞行沿用构型编号。
2. 复制 [forecast.csv](forecast.csv)。每行填写 `record_id,configuration_id,result_file`，例如 `F001,C01,F001/result.json`。文件路径相对于登记表，指向完整散布报告。表内不放实测结果。用独立目录保存观测卡。
3. 在源码根目录运行以下命令。示例使用已忽略的目录。工具只读登记表及其引用的预测，写入新文件。封存后请独立保管终端打印的 SHA-256、封存单及时间记录。

```sh
python -m tools.research.gps_validation seal outputs/gps/forecast.csv outputs/gps/forecast.lock.json
```

封存单包含版本、种子、试验数、求解器计数、回退次数、有效数、原始导出指纹和预测值。点预测分别取全部数值落点的东、北分量中位数及对应最高点中位数，包含被模型范围标记的行。椭圆沿用全部落点的分割校准算法，中心可能与点预测不同。缺行、取消、截断或失败时无法形成完整预测，须在原始登记中保留失败原因，避免按观测结果筛选试验。

## 揭盲后核对

将独立保管人交付的[匿名数据卡](../../docs/FLIGHT_CARD.md)放在单独的 `cards` 目录，一次飞行一个 JSON。每张卡填入对应的两个编号和 `"role": "validation"`。T0、T1、T2 都能核对最高点。GPS 落点用米，向东和向北为正。练习时将下面的完整示例存为 `outputs/gps/cards/F001.json`。

```json
{
  "tier": "T0",
  "record_id": "F001",
  "configuration_id": "C01",
  "role": "validation",
  "motor": "synthetic-demo",
  "launch_mass_kg": 0.245,
  "apogee_m": 240.0,
  "landing": {"east_m": -23, "north_m": -68, "confirmation": "gps", "uncertainty_m": 3}
}
```

在 macOS 终端中用 `RECEIPT="封存时的64位摘要"`，在 PowerShell 中用 `$RECEIPT = "封存时的64位摘要"`，把引号内的文字替换成事先独立保存的摘要。再运行下面的命令。封存单指纹不符、重复编号、构型不符或混入标定卡时停止。已有文件不会被覆盖。

```sh
python -m tools.research.gps_validation score outputs/gps/forecast.lock.json outputs/gps/cards outputs/gps/score.json --receipt "$RECEIPT"
```

练习的 `score.json` 中，`registered`、`cards` 和 `gps_n` 都应是 1。修改封存单后摘要会改变，核对失败时应查找原件。若要重新演练，请换一个新目录。

## 解读分母与残差

每条残差取预测减实测。报告给出最高点绝对相对误差中位数、GPS 水平向量误差中位数、逐构型样本数和预测椭圆命中情况。缺卡、无落点、人工确认、未确认分别计数。仅已确认的 GPS 落点进入水平统计，只有同时具有预测椭圆的记录进入覆盖率分母。小样本描述椭圆、退化椭圆和 Sobol 描述区域不计入。空分母返回 `null`。

同一构型的多次飞行可能相关。脚本核对文件。独立保管、记录真实性、预测时间和传感器质量需另查原始凭证。实测风和预报风的来源应分别存档。演练和事后复算请另存，不计入盲测。
