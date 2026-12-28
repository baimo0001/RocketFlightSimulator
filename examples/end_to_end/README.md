# 用合成数据完成推力导入、标定与散布

[使用手册](../../docs/README.md) · [配置环境](../../docs/INSTALL.md#从源码运行) · [桌面练习](#在界面中运行) · [命令行](#从源码一条命令运行)

这套数据用于练习软件操作，推力与飞行记录均由仿真和噪声合成，生成时使用固定的随机种子。文件按[MIT许可证](../../LICENSE)公开。

| 文件 | 内容 |
| --- | --- |
| `project_A.json`、`project_B.json` | 两次合成飞行的输入，起飞质量分别为 0.245 kg、0.255 kg。初始 k 均为 1 |
| `hx711_synthetic.csv` | 采集卡格式推力，含点火前后基线、采集段 1 和 0.25 N 零偏 |
| `thrust_si.csv` | 同一记录处理后的标准 SI 推力曲线，可直接导入 |
| `altimeter_A.csv`、`altimeter_B.csv` | 秒、米高度记录，含 0.08 m 标准差噪声和一个+600 m 气压尖峰 |
| `dispersion.json` | 48 次、种子 7701、B 档、平均风速 0.5 m/s 的入门设置 |
| `diagnostic_project.json`、`diagnostic_dispersion.json` | 单独的 1 m 导轨、8 m/s 风预警演示，保留提示及全部落点 |
| `leave_one_out.json` | 对应项目和记录的双向留一清单，B 次增加 10 g 载荷 |
| `metadata.json` | 已知 k=1.3、生成种子、输入单位和生成条件 |

## 在界面中运行

使用同一目录下的完整文件集。Windows 在解压目录的 `examples/end_to_end` 中查找。Mac 的位置见[示例在哪里](../../docs/INSTALL.md#示例在哪里)。

1. 打开 `project_A.json`。在发动机页选择“导入推力记录”，导入 `hx711_synthetic.csv`。选择采集段 1、未滤波牛顿列，去皮 0.25 N，识别阈值 0.1 N，起止时间留空。也可以直接导入 `thrust_si.csv`。
2. 运行仿真，检查推力曲线和飞行结果。初始 k=1，尚未与高度记录拟合。
3. 打开“实飞标定”，载入 `altimeter_A.csv`，时间列选 `time_s`（秒），高度列选 `altitude_m`（米）。设置中值窗口 5、点火时钟 2 s 和发射点高度基准 100 m，使用最高点拟合。
4. 点 **开始标定**，核对摘要后点 **应用到当前项目**，再保存到新文件。检查实测/仿真叠图，确认单点尖峰被滤掉。反推的 k 应在 1.3 附近。
5. 打开“落点散布”，载入 `dispersion.json`，运行并导出报告。k 来自上一步保存的项目，k 的相对标准差沿用标定估计值。先查看有效样本比例和全部数值落点范围，再查看有效样本椭圆。

入门项目使用 3 m 有效导轨，合成标定飞行风速为 0.8 m/s，散布风速为 0.5±0.05 m/s（均值±标准差）。回收改为燃尽后 4.5 s 触发、0.5 s 充气，避免延迟至最高点之后的反向来流主导攻角读数。此延时对应给定推力和质量的合成案例。更换发动机或箭体后，需按新构型重新评估。规则阈值和标定包络检查保持默认。

48 次仅演示数据流。标定摘要另列各误差分量，传入散布的条件标准差只反映测量与峰值识别。

## 从源码一条命令运行

在仓库根目录，用已安装依赖的 Python 环境执行以下命令。

```sh
python -m tools.run_example --output validation/end-to-end --trials 48 --workers 2 --with-holdout --with-diagnostic
```

命令实际调用应用的 CSV 导入、标定、报告和多进程散布入口。输出 `summary.json`、`calibration/project.json`、高度叠图 `calibration/calibration.png`、入门散布报告 `dispersion/report.html`、独立预警报告 `diagnostic/report.html` 和双向留一结果 `holdout/leave_one_out.json`。不需要预警演示时省略 `--with-diagnostic`。

若只运行标定，可单独执行下一条命令。

```sh
python app.py --project examples/end_to_end/project_A.json --thrust-csv examples/end_to_end/hx711_synthetic.csv --thrust-segment 1 --thrust-zero 0.25 --thrust-threshold 0.1 --calibrate examples/end_to_end/altimeter_A.csv --time-column time_s --altitude-column altitude_m --time-unit s --altitude-unit m --launch-time 2 --altitude-offset 100 --median-window 5 --export validation/example-calibration
```

随后以 `validation/example-calibration/project.json` 为输入运行散布，标定后的 k 会随项目继续使用。

```sh
python app.py --project validation/example-calibration/project.json --monte-carlo 48 --workers 2 --mc-config examples/end_to_end/dispersion.json --export validation/example-dispersion
```

## 生成条件与验收范围

生成器为 `tools/generate_example_data.py`。输入项目使用 schema 2、圆锥头锥和等径箭身，可由已发布的 v1.5.0 读取。原始推力点、去皮设置和 CSV 来源哈希会保存在标定后的项目中。

```sh
python -m tools.generate_example_data --output validation/regenerated-example
```

数据由生产求解器生成，因此反推 k 和留一结果只检查流程、自洽性及噪声处理。独立方程、解析解和扩展构型对照见[验证指南](../../docs/VALIDATION.md)。生成的 B 记录使用不同载荷与独立噪声，留一清单保留各自项目，避免把质量变化误当成阻力变化。

## 核对 3.1.0 的输出

在 Apple 芯片 Mac 上以编译扩展运行上面的 48 次命令，逐项核对 `summary.json`。字段的末位或临界提示数可能受版本和构建影响。

| 字段 | 本次复算 | 读法 |
| --- | ---: | --- |
| `fitted_k` | 1.299625829 | 已知合成真值为 1.3。先确认量级，再看曲线与残差。 |
| `trials_completed` / `valid_landings` | 48 / 48 | 已完成，全部数值落地且在适用范围内。 |
| `model_sensitivity` | 48 低、0 高、0 未评估 | 逐次比较已启用。 |
| `calibration_extrapolations` | 32 | 标定外推与模型敏感度单独统计。 |
| `risk_example.layers.error_risk` | 33 低、15 高、0 未评估 | 来自独立的教学输入 `risk_demo.json`，不与第一批合并。 |
| `diagnostic_case.warned` | 48 | 仅在传入 `--with-diagnostic` 时检查该组。 |

打开 `holdout/leave_one_out.json`。第一行结果留出 A，用 B 估计的倍率预测 A。另一行留出 B，用 A 的倍率预测 B。每行的 `held_out_sha256` 应与本行训练文件的指纹不同。留一结果只检验这套合成流程。

## 与旧归档对照

[2.0 归档](../../validation/v2_diagnostics/tutorial.json)的合成真值为 1.3。当时最高点法得到 1.299625821。当时示例打开了逐次敏感度比较，48 次都数值落地、通过范围硬条件且未触发敏感度提示。其中 32 次超出标定范围。标定范围与敏感度分别计数。

当时的 48 次命令另行运行 `risk_demo.json` 和 `risk_dispersion.json`，生成 `risk_demo/report.html`。此例有 34 个低敏感度、14 个触发提示、0 个未评估。构型来自开发集，只用于演示，不计入独立验证。

启用 `--with-diagnostic` 另跑专门的提示示例，`--with-holdout` 生成标定留一结果。这些历史计数用于和旧报告对照。复算 3.1.0 时请查看本次导出的 `summary.json`。
