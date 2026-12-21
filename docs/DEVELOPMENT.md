# 开发指南

Python 入口是 `app.py`。Windows 和 macOS 图形界面使用 Tkinter/ttk，绘图使用 Matplotlib，数值计算使用 NumPy 和 SciPy。图形界面和命令行共用计算入口。

普通仿真和落点散布都调用 `kernel.py`，`spatial.py` 仅适配散布输入输出。`dispersion.py` 负责抽样和spawn进程池，`dispersion_stats.py` 负责统计，`dispersion_report.py` 负责导出，`dispersion_ui.py` 负责Tk交互。入口在参数解析前调用 `multiprocessing.freeze_support()`；不能将线程中的GUI对象传入工作进程。GUI回归在所有平台逐测试独立进程执行，`tools/smoke_package.py` 还会检查冻结程序的1/2进程复现和真实落点窗口。

可用 `python -m tools.benchmark_dispersion --trials 1000 --workers 4 --output validation/mc-benchmark` 测量完整GUI运行。记录包含计算耗时、连同绘图导出的总耗时及10ms心跳实际间隔；窗口需先映射所有者再创建Toplevel，避免截图或测量时被主窗遮挡。保留异常轮次，不只发布最好的一次。

| 路径 | 职责 |
| --- | --- |
| `rocket/gui.py`、`rocket/ui_style.py` | 中文界面、组件编辑、主题与图表交互 |
| `rocket/plot_view.py` | 后台绘制曲线，向 Tk 提交完整图像，保留图表导航 |
| `rocket/project.py` | 项目格式、参数校验、文件加载与保存 |
| `rocket/pipeline.py` | 运行一次仿真并返回输入快照、分析及飞行结果 |
| `rocket/flight.py`、`rocket/spatial.py` | 普通仿真与散布的兼容入口 |
| `rocket/kernel.py`、`rocket/dynamics.py` | 共用事件积分、平动及箭轴姿态方程 |
| `rocket/environment.py`、`rocket/wind.py`、`rocket/mass.py`、`rocket/recovery.py` | 环境、风场、质量惯量与回收接口 |
| `rocket/geometry.py`、`rocket/aerodynamics.py`、`rocket/analysis.py` | 共用外形、气动关联式、静稳定与结构校核 |
| `rocket/report.py` | PNG、CSV、JSON 和 HTML 报告 |
| `tests/`、`tools/` | 回归测试与外部对照适配器 |

## 验证改动

```powershell
.\.venv\Scripts\python.exe -m tools.ci_tests
.\.venv\Scripts\python.exe validate_matrix.py
```

图形界面测试请在可以创建 Tk 窗口的桌面环境运行。改动涉及项目格式时，用旧项目和新增示例各验证一次打开、运行、保存与再次打开。修改计算模块时，在提交说明中列明模型假设、输入和预期误差。报告问题时可附去除个人路径、备注和实验数据后的最小示例。

## 测量界面速度

在空闲桌面上分别运行以下命令，每次返回一条 JSON 记录：

```powershell
.\.venv\Scripts\python.exe -m tools.benchmark_desktop startup
.\.venv\Scripts\python.exe -m tools.benchmark_desktop interaction
```

比较版本时使用同一个脚本，分别从对应源码目录启动，并把 `PYTHONPATH` 设置为该目录。顺序交替，每版每个场景至少保留 7 轮，比较中位数。启动计时从 Python 入口开始到主窗口可见；交互记录包括参数读取、12 次切页、15 次连续缩放、仿真出图和发动机页首次打开。后台绘图期间测量 Tk 事件间隔，以观察界面停顿。源码测速不包含解释器与打包程序的引导时间。

交互脚本使用与入口相同的 Windows DPI 感知和窗口显示步骤；高 DPI 下不能用虚拟化后的界面代替实际程序测量。完整数据见 [1.2.2 测速记录](releases/v1.2.2-performance.json)。Tk 窗口只在主线程操作，绘图与导出共用一个后台执行器；改动线程或退出路径时，应保留工作线程垃圾回收、窗口关闭后的已确认导出、隐藏页停止重试及 DPI 变化的回归验证。

Tk 图片样式的中心区域会被平铺，不能依赖极小图片充当可自由缩放的背景。标签页背景应使用足够大的纯色区域，同时显式设置较小的最小宽高，保持标签按内容布局。`test_notebook_repaint_cost_stays_close_to_native_tk` 将真实窗口的重复重绘与原生 Tk 元素比较，防止这类底层绘制开销被 Python 回调分析遗漏。

## 本地快速检查

Windows 和两个 macOS 架构均使用 Python 3.12。以下命令从仓库根目录运行，先激活相应虚拟环境。构建扩展需要对应平台的 C 编译器。缺少扩展时普通仿真沿用 Python 路径。

```sh
python -m pip install -r requirements.txt Cython==3.0.12 setuptools==75.8.0 pytest==9.2.0 ruff==0.14.10
python -m tools.ci.lint
ruff check --select C901 --config 'lint.mccabe.max-complexity=30' rocket/kernel.py rocket/project.py rocket/ork_import.py rocket/dynamics.py
python -m tools.ci.source_baseline
python tools/build_native.py build_ext --inplace
python -m tools.research.review_platforms
python -m tools.research.review_tables
python -m tools.research.gust_review
python -m tools.research.mesh_review
python -m pytest -q tests/test_mesh_followup.py
python -m pytest -q tests/test_flight_protocol.py
python -m pytest -q tests/test_core.py tests/test_rotation.py tests/test_acceleration.py tests/test_kernel_review.py tests/test_sampling_curve.py tests/test_model_sensitivity.py tests/test_flight_card_schema.py tests/test_sampling.py tests/test_research.py tests/test_development_checks.py
python -m tools.v2_invariants quick.csv --profile matrix --size 20 --workers 2
```

每次推送和拉取请求由 [ci.yml](../.github/workflows/ci.yml) 运行上述检查和独立的非 GUI 回归。Ruff F/B 检查覆盖应用、工具和测试，按文件、规则、诊断和原代码行指纹识别已登记的 213 条历史告警，任何新增告警都会失败。改动模型时应先复算对应的数值对照并审查差异，再更新开发分支指纹。当前开发指纹与 v2.0.0 原协议独立保留，不修改旧判定。历史数据复算检查归档能否重现，包含已知失败。它和下述原生平台放行检查分别运行。

[parity.yml](../.github/workflows/parity.yml) 在本特性分支的内核和验证工具变更时触发，并为默认分支保留每日 19:17 UTC 定时入口。正式发布复用同一工作流。Windows x64、macOS arm64 和 Intel 分别逐例对照 120 个固定网格基准、记录 600 个兼容阵风伞降，各自重复 1,000 个标准阵风项目和 1,000 个混合项目，再两两比较。独立 Linux 作业检查单一几何和多构型的快速档、编译诊断量、固定网格和收敛。兼容模式的候选倍率与原 90 例回归分别记录，具体口径见[判定规则](REVIEW_PROTOCOL.md)。

[抽样曲线工作流](../.github/workflows/sampling.yml) 在本分支的曲线脚本变更时按种子划为十组，也可手动运行。每组只传递重复统计量。合并时检查实际求解器、种子唯一性和前缀完整性。该实验包含 409,600 次仿真。完整命令及输出见[工具说明](../tools/README.md)。

[固定网格第二版](FIXED_V2.md)的专项工作流见 [fixed-v2.yml](../.github/workflows/fixed-v2.yml)。使用冻结的同一份自适应解对照三台原生机器，单独校验 120 例第二版基线。旧的兼容固定网格工作流仅保留手动研究入口。每次开发检查离线核验三平台档案和外部对照，保留外部时差失败。

## 复算开发指标

```sh
python -m tools.benchmark_trial trial.json --repeats 5
python -m tools.benchmark_modes modes.json
python -m tools.benchmark_chart_phases chart.json
python -m tools.benchmark_pool pool.json --workers 4 --trials 256 --rounds 3
python -m tools.verify_presets presets.json --workers 4
python -m tools.verify_fixed fixed.json --workers 4
python -m tools.benchmark_sampling sampling.json --backend lsoda --workers 4
python -m tools.benchmark_sampling sampling-fixed.json --backend fixed --workers 4
```

图形时延测量需要桌面会话。计时请避开其他仿真负载，保留首轮与稳态结果。采样比较使用固定的种子清单，目标未通过时会写入结果并以状态码 1 退出。中断后在源码、扩展和配置未变时，给相同命令添加 `--resume`。每批写入后原子替换文件，恢复时检查求解器、种子顺序和落点数。研究脚本说明见[工具索引](../tools/README.md)，实测数据和限制见[开发验证](DEVELOPMENT_VALIDATION.md)。

两端构建脚本均用 `tools.ci.bundle_docs` 暂存离线手册和许可文件，研究数据及截图留在源码仓库。安装包冒烟测试会在解压后核对手册并调用 `--check-card`。

## 构建 Windows 便携包

按 README 建好环境，然后安装打包工具：

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller
.\build.ps1
```

可用 `-Python` 指定另一个环境的 Python 可执行文件。构建输出为 `dist/RocketFlightSimulator/`。分发时压缩整个目录。发布前应将其复制到另一目录，再用其中的 EXE 打开示例、运行仿真并导出报告。

默认生成未签名的 Windows 包。需要签名时，在当前用户的个人证书库安装带私钥的代码签名证书，将 Windows SDK 的 [SignTool](https://learn.microsoft.com/en-us/windows/win32/seccrypto/signtool) 加入 PATH，用本机环境变量指定证书指纹和可信的 RFC 3161 时间戳服务。脚本对主 EXE 签名，要求 SHA-256 文件摘要、时间戳、有效证书和预期的签名人。参数不全会停止构建。

```powershell
.\build.ps1 -CertificateThumbprint $env:RFS_WINDOWS_THUMBPRINT -TimestampUrl $env:RFS_TIMESTAMP_URL
```

## 构建 macOS 便携包

使用与目标芯片架构一致的 Python 3.12。运行 `python3.12 -m tkinter` 可检查 Tkinter 是否可用。配置好 README 中的虚拟环境后执行：

```bash
.venv/bin/python -m pip install pyinstaller==6.22.3
bash build_macos.sh
.venv/bin/python tools/smoke_package.py release/RocketFlightSimulator-macOS-*.zip
```

构建生成 `dist/RocketFlightSimulator.app` 及对应架构的 ZIP。发布流程分别在 Windows、macOS Apple 芯片和 macOS Intel 运行器上打包。每份 ZIP 都会在解压后启动应用，打开四个示例，验证四个曲线页及报告导出；同时核对文档副本、许可证和公开合成数据的导入、标定及散布流程。

默认仅做本地临时签名。正式签名需配置钥匙串中的 Developer ID Application 完整身份名（`RFS_MAC_IDENTITY`）及 notarytool 凭据配置名（`RFS_NOTARY_PROFILE`）。经授权提交 Apple 后方可运行 `bash build_macos.sh --notarize`。该命令由 [PyInstaller](https://pyinstaller.org/en/stable/feature-notes.html#macos-binary-code-signing) 对内嵌二进制签名，再签署应用并提交 [Apple 公证](https://developer.apple.com/documentation/security/customizing-the-notarization-workflow)。只有公证被接受、票据装订和 Gatekeeper 检查通过，才会生成分发 ZIP。两平台的私钥、密码和公证凭据均留在本机。当前工作流未启用正式签名或公证。

提交内容以源码、公开示例、文档和测试为主。`.gitignore` 已忽略构建产物、虚拟环境、运行日志和本地验证输出。

## 发布版本

按[3.0 发布标准](V3_RELEASE_CRITERIA.md)逐项填写[验收单](releases/v3.0.0-readiness.md)。推送到 `qualify-*` 验收分支，或在普通分支手动运行 Desktop release 并留空 `release_tag`，均只预演。工作流包含三平台固定网格专项、兼容时差退化检查、千次双重抽查和旧版读取验证。单独核对开发检查和交付范围后再决定是否发布。

获准发布后，确认已更新 `rocket/__init__.py` 的版本号和 `docs/releases/vX.Y.Z.md`，合并到主分支后，在 GitHub Actions 的 **Desktop release → Run workflow** 选择 `main` 并填写对应 `release_tag`（如 `v1.6.0`）。留空时只构建。正式发布会在三个原生平台完成全部回归、数值矩阵和解压启动检查，再创建指向本次主分支提交的版本标签与 GitHub Release，上传三个安装包、源码和 SHA-256 清单。版本不匹配或已有标签指向其他提交时拒绝发布。也保留直接推送版本标签触发的发布方式。所有发布入口均检查提交与 main 一致，扫描随包手册中的未发布标记，并将压缩包指纹与独立运行器的自检回执比对。

也可以在合并后创建指向当前main提交的`release/vX.Y.Z`分支请求发布。发布任务校验分支名、源码版本及main提交完全一致，再创建标签和Release；其他`release/**`分支只构建。此入口与手动发布共用全部原生测试和打包检查。
