# 命令行复算与批量导出

[4.2.0 试车批次与误差分解](#420-试车批次与飞控误差分解) · [六自由度飞控日志](#六自由度飞控日志) · [多级飞行和配对比较](#六自由度多级工程) · [4.0.0 复算记录](releases/v4.0.0.md#命令行复现)

[文档首页](README.md) · [配置 Python 3.12](INSTALL.md#从源码运行) · [图形界面](USAGE.md) · [开发工具](../tools/README.md)

以下命令从含 `app.py` 的源码根目录执行，使用已激活的虚拟环境。每行是一条完整命令。用 `python app.py --help` 查看本版参数。路径含空格时用双引号括起来。每次实验使用新的输出目录，避免同名报告被覆盖。

## 第一次在终端运行

1. 先按[源码安装步骤](INSTALL.md#从源码运行)准备环境。只想点按钮操作时，直接使用[桌面教程](USAGE.md)。
2. 在终端输入 `python app.py --help`。看到包含 `--project` 和 `--export` 的参数列表，说明目录和解释器已经选对。若提示找不到 `app.py`，先回到包含这个文件的文件夹。
3. 复制[两种演示输入](#两种演示输入)中的第一行命令，按回车。`--demo` 选内置演示，`--preset fast` 选快速档，`--run` 执行一次仿真，`--export` 后面写报告目录。
4. 打开 `outputs/demo-fast/report.html`，将最高高度和落地时间与[演示输入表](#两种演示输入)核对。第二次运行前换一个输出目录名，例如 `outputs/demo-fast-02`。

## 六自由度飞控日志

```sh
python app.py --project examples/飞控核对/六自由度单级.json --run --flight-log examples/飞控核对/合成飞控.csv --export outputs/imu-demo
```

飞控核对导出需要新目录或空目录，避免覆盖原始日志或混入旧图。上例使用合成记录。打开 `outputs/imu-demo/report.html` 核对起飞对时、峰高和角速度。去掉 `--export` 和输出目录可只打印摘要。输入须为带时标的机体系测量记录，详见[飞控 CSV](FLIGHT_LOG.md)。标准 B 档六自由度在编译扩展可用时自动加速。运行结果各段的 `calc_path` 显示 `compiled` 或 `python`。

## 两种演示输入

```sh
python app.py --demo --preset fast --run --export outputs/demo-fast
python app.py --project examples/教学演示.json --run --export outputs/demo-file
```

| 输入 | 结果检查 | 解释 |
| --- | --- | --- |
| `--demo --preset fast` | 最高点约 246.14 m，落地约 56.82 s | 对应桌面新建模板的数值设置 |
| `--project examples/教学演示.json` | 最高点约 246.14 m，落地约 56.98 s | 沿用文件里的重力、回收和求解设置 |

`--run` 执行单次仿真。未传 `--project` 时从内置模板开始。命令行单次复算若要匹配桌面新建的快速档，请显式传 `--preset fast`。打开输出目录的 `report.html` 看图，或比较两份 `events.csv` 的 `apogee`、`deployment` 和 `landing` 行。程序把文件直接写进 `--export` 指定的目录。

## 六自由度多级工程

```sh
python app.py --project examples/山谷三级与分段回收.json --run --export outputs/valley-three
python app.py --project examples/三级飞行与脱离级余推.json --run --export outputs/overlap
python app.py --project examples/山谷三级与分段回收.json --monte-carlo 32 --compare-variants --seed 12345 --workers 2 --export outputs/valley-paired
```

第一条命令生成分段曲线和离线 `replay.html`。检查 `flight.csv`、`booster_1.csv`、`booster_2.csv`、`upper.csv` 和 `payload.csv` 时，用 `time_s` 对齐同一时刻。各段只在自己的飞行区间内有记录。第二条命令演示一级带着余推分离。在 `stage_history.csv` 中找到第一级，分离时刻为 0.65 s，燃尽时刻为 0.75 s。第三条命令读取项目中的平地对照快照，运行 32 次配对，输出 `paired.json` 和 `paired.csv`。六自由度、地形或多级动力启用时，建议选择自适应积分。请求固定网格会回退至 LSODA。

## 用相同输入跑 100 次散布

```sh
python app.py --project examples/教学演示.json --monte-carlo 100 --seed 20261207 --workers 2 --export outputs/disp-100
```

这条命令保留教学项目的平均风速 0 m/s，仍会抽取风速扰动。要复现[带 3 m/s 北风的落点图](MONTE_CARLO.md#命令行与复现)，还需载入该例的配置。两次运行中的第 1 次试验可以帮助你核对文件。只载入教学项目时，落点约为东 35.18 m、南 105.99 m。再载入 `落点散布设置.json` 后，约为东 75.80 m、南 227.57 m。

1. 在 `result.json` 看 `requested`、`completed`、`cancelled` 和 `stop_reason`。本例应完成 100 次。在 `summary.layers` 核对 `numerical` 和 `in_scope`。未打开模型比较时，`error_risk.unassessed` 可以是 100。
2. 在 `trials.csv` 查看每行的 `status`、`east_m`、`north_m` 和 `solver_id`。负的北向坐标表示落在发射点以南。固定网格发生整次回退时，`fixed_fallback` 会标记该行。
3. 在 `summary.grid_check` 和 `summary.reference_check` 分别看半步与紧容差抽查。编译版标准 B 的这批 100 次只够一次半步抽查，未满 500 次，后者显示 `unassessed`。

要在相同抽样下对比快速档，可复用上一步的设置，保留同一项目和种子。

```sh
python app.py --project examples/教学演示.json --mc-config outputs/disp-100/result.json --monte-carlo 100 --preset fast --workers 2 --export outputs/disp-fast
```

用试验 `index` 逐一对齐两份 `result.json` 中的 `trials`，先比较 `inputs` 是否相同，再比较 `east_m` 和 `north_m`。快速档不生成固定网格抽查项。

`--mc-config` 可读[独立配置](../examples/落点散布设置.json)或散布结果中的 `config`，不会替你选取火箭项目。次数以 `--monte-carlo` 为准，显式传入的 `--seed` 和 `--workers` 覆盖同名配置。命令行不会自动把项目中保存的整套散布参数带入本次运行。要复算整批，请同时保留原项目和完整配置。

### 档位如何生效

散布数值档位按以下顺序取第一个明确给出的值。

1. 命令行 `--preset`。
2. `--mc-config` 的 `numerical_preset`。
3. 项目 `montecarlo.numerical_preset`。
4. 默认值 `fixed`。

| 参数值 | 作用 |
| --- | --- |
| `project` | 跟随项目的单次求解设置 |
| `fast` | 相对容差 10⁻⁵，姿态步长上限 0.02 s |
| `reference` | 相对容差 10⁻⁷，姿态步长上限 0.01 s |
| `fixed` | 请求固定网格 DOP853，需编译版内置标准 B。详见[资格与回退](MONTE_CARLO.md#开伞时的逐次保护)。 |

从固定网格切回 `fast` 或 `reference` 会恢复 LSODA。已有其他自适应积分器时，两档调整容差和姿态步长。常规参考档与抽检专用的紧容差 LSODA 设置不同。

### 大批量逐行保存

```sh
python app.py --project examples/教学演示.json --monte-carlo 8 --seed 20261207 --workers 2 --trials-jsonl trials-test.jsonl
```

先用 8 次确认输出为 8 行 JSON，再增加次数。`--trials-jsonl` 要求使用尚未创建的目标文件，最多 50,000 次，并关闭自动停止。它与 `--export` 互斥。中断时保留已写出的行。如需椭圆、汇总图或完整报告，使用常规散布，最多 20,000 次。

## 风速扫描

```sh
python app.py --project examples/教学演示.json --wind-scan 4 --wind-step 2 --wind-tolerance 0.1 --export outputs/wind
```

先读 `wind-scan.csv` 的 0、2、4 m/s 三行。教学文件的本机复算最高点依次约为 246.14、243.65、236.05 m。`wind-scan.json` 记录规则和细化过程，`wind-scan.png` 与 `report.html` 展示曲线。当所有采样点均通过，4 m/s 仍只是本次扫描的上限。参见[风速扫描的判读](VALIDITY.md#风速扫描)。

## 其他可直接运行的例子

| 目标 | 入口与结果 |
| --- | --- |
| 从推力记录到标定、散布和留一 | [合成示例](../examples/end_to_end/README.md)，先读 `summary.json` |
| 比较 ORK 中保存的时序 | [离线对照](ORK_IMPORT.md)，先读 `metrics.csv` |
| 检查一张匿名卡 | `python app.py --check-card examples/flight_cards/T2.json`，见[数据卡](FLIGHT_CARD.md) |
| 复核平台 | `python app.py --platform-check --check-output check-310.json`，见[自检判读](INSTALL.md#运行-100-例自检) |

### 用桌面包运行

应用入口支持上面的 `app.py` 参数。`python -m tools.…` 属于源码工具。Windows 窗口版可能不显示终端输出，可等待进程退出后检查报告文件。下例从含 EXE 的目录运行。

```powershell
Start-Process -Wait -FilePath .\RocketFlightSimulator.exe -ArgumentList "--demo --preset fast --run --export demo-fast"
```

Mac 在包含应用的可写目录运行以下命令。

```sh
./RocketFlightSimulator.app/Contents/MacOS/RocketFlightSimulator --demo --preset fast --run --export demo-fast
```

排查差异时先比软件版本和 `project.json`，再比实际求解器与回退记录。要共享结果，请先检查输入快照、备注、地理位置和标定原始记录。

## 原始加速度记录的校正

用 `--calibrate-port` 导入原始箭轴比力时，可追加 `--correct-raw-accel`，按当前项目的六面标定比例与零偏校正输入。需要工程已启用加速度计传感器误差并填写校正值。数据须以箭头向上为正。已经校正、已经去重力或使用垂向净加速度时请省略此选项。详见[加速度计设置](SEPARATION.md#加速度计误差与清零)。

## 4.2.0 试车批次与飞控误差分解

从源码根目录运行，输出目录用新路径。桌面包可从“仿真”菜单选择相同功能。

    python app.py --project examples/飞控核对/六自由度单级.json --run --flight-log examples/飞控核对/合成飞控.csv --export outputs/log42
    python app.py --project examples/飞控核对/六自由度单级.json --thrust-batch examples/试车批次/batch.json --export outputs/batch42

[飞控核对字段](FLIGHT_LOG.md) · [批次清单与区间含义](THRUST_BATCH.md)
