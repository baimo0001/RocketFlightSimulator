# 开发指南

[文档首页](README.md) · [架构](ARCHITECTURE.md) · [快速检查](#本地快速检查) · [文档打包](#核对文档与离线手册) · [发布](#发布版本)

先[配置 Python 3.12](INSTALL.md#从源码运行)，用[单次和散布示例](CLI.md)检查输入、输出目录和求解路径。应用入口是 [`app.py`](../app.py)。Windows 和 macOS 图形界面使用 Tkinter/ttk，绘图使用 Matplotlib，数值计算使用 NumPy 和 SciPy。图形界面和命令行共用计算入口。

普通仿真和落点散布都调用 `kernel.py`，`spatial.py` 仅适配散布输入输出。`dispersion.py` 负责抽样和 spawn 进程池，`dispersion_stats.py` 负责统计，`dispersion_report.py` 负责导出，`dispersion_ui.py` 负责 Tk 交互。

入口在参数解析前调用 `multiprocessing.freeze_support()`。工作进程只接收计算数据，GUI 对象留在界面线程中。GUI 回归在所有平台逐测试独立进程执行，`tools/smoke_package.py` 还会检查冻结程序的 1/2 进程复现和真实落点窗口。

可用 `python -m tools.benchmark_dispersion --trials 1000 --workers 4 --output validation/mc-benchmark` 测量完整 GUI 运行。记录包含计算耗时、连同绘图导出的总耗时及 10 ms 心跳实际间隔。窗口需先映射所有者再创建 Toplevel，避免截图或测量时被主窗遮挡。保留异常轮次，不只发布最好的一次。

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

在源码根目录运行。没有桌面会话时，可执行与推送工作流相同的非界面回归。下面两条命令在安装开发依赖并构建扩展后运行。

```sh
python -m pytest -q tests --ignore=tests/test_gui.py --ignore=tests/test_calibration_gui.py --ignore=tests/test_dispersion_gui.py --ignore=tests/test_port_ui.py --ignore=tests/test_ui_performance.py
python validate_matrix.py
```

有桌面会话时，以下 PowerShell 命令还会运行 Tk 交互测试。

```powershell
.\.venv\Scripts\python.exe -m tools.ci_tests
.\.venv\Scripts\python.exe validate_matrix.py
```

图形界面测试请在可以创建 Tk 窗口的桌面环境运行。改动涉及项目格式时，用旧项目和新增示例各验证一次打开、运行、保存与再次打开。修改计算模块时，在提交说明中列明模型假设、输入和预期误差。报告问题时可附去除个人路径、备注和实验数据后的最小示例。

## 核对文档与离线手册

修改安装、界面或命令行教程后，用干净输出目录重跑文中的示例。原始基准和协议保留各自版本，不把一次复算输出直接写回归档。

```sh
python -m tools.ci.release_materials
python -m tools.ci.bundle_docs
python -m pytest -q tests/test_release_materials.py
```

离线文件在 `build/user-manual`。构建会重建这个目录。在[打包清单](../tools/ci/bundle_docs.py)维护要随包提供的手册和教程图。其他研究文件、源码和截图链接指向 GitHub。正式构建通过 `GITHUB_SHA` 定位提交。Windows 外层的说明文件名为 `使用说明.md`，手册之间从 `docs/README.md` 导航。

## 测量界面速度

在空闲桌面上分别运行以下命令，每次返回一条 JSON 记录：

```powershell
.\.venv\Scripts\python.exe -m tools.benchmark_desktop startup
.\.venv\Scripts\python.exe -m tools.benchmark_desktop interaction
```

以下是桌面启动和交互响应的历史比较方法。3.1.0 批量加速结论另按[每平台 9 组交替计时](V31_VALIDATION.md#310-三平台计时)计算。

比较版本时使用同一个脚本，分别从对应源码目录启动，并把 `PYTHONPATH` 设置为该目录。顺序交替，每版每个场景至少保留 7 轮，比较中位数。启动计时从 Python 入口开始到主窗口可见。交互记录包括参数读取、12 次切页、15 次连续缩放、仿真出图和发动机页首次打开。后台绘图期间测量 Tk 事件间隔，以观察界面停顿。源码测速不包含解释器与打包程序的引导时间。

交互脚本使用与入口相同的 Windows DPI 感知和窗口显示步骤。高 DPI 下请直接测量实际程序的界面，排除虚拟化缩放的影响。完整数据见 [1.2.2 测速记录](releases/v1.2.2-performance.json)。Tk 窗口只在主线程操作，绘图与导出共用一个后台执行器。改动线程或退出路径时，应保留工作线程垃圾回收、窗口关闭后的已确认导出、隐藏页停止重试及 DPI 变化的回归验证。

Tk 会平铺图片样式的中心区域。制作背景时需按目标尺寸和重复方式设计图片。标签页背景应使用足够大的纯色区域，同时显式设置较小的最小宽高，保持标签按内容布局。`test_notebook_repaint_cost_stays_close_to_native_tk` 将真实窗口的重复重绘与原生 Tk 元素比较，防止这类底层绘制开销被 Python 回调分析遗漏。

## 本地快速检查

Windows 和两个 macOS 架构均使用 Python 3.12。以下命令从仓库根目录运行，先激活相应虚拟环境。构建扩展需要对应平台的 C 编译器。缺少扩展时普通仿真沿用 Python 路径。构建会同时生成 `_point` 和 `_rigid`。设置环境变量 `NEBULA_PURE_PYTHON=1` 可强制使用 Python 参照。更改 pyx 或 pxi 后重新编译。随机导数核对、逐字节回归和交错计时见[六自由度验收](../validation/development/v41/native/README.md)，实飞对照见[预登记方案](../validation/development/v41/protocol.md)。`check_rigid` 的输出路径应为新文件。

```sh
python -m pip install -r requirements.txt Cython==3.0.12 setuptools==75.8.0 pytest==9.2.0 ruff==0.14.10
python -m tools.ci.lint
ruff check --select C901 --config 'lint.mccabe.max-complexity=30' rocket/kernel.py rocket/project.py rocket/ork_import.py rocket/dynamics.py
python -m tools.ci.source_baseline
python tools/build_native.py build_ext --inplace
python -m tools.check_rigid validation/rigid-parity.json
python -m tools.research.review_platforms
python -m tools.research.review_tables
python -m tools.research.gust_review
python -m tools.research.mesh_review
python -m pytest -q tests/test_mesh_followup.py
python -m pytest -q tests/test_flight_protocol.py
python -m pytest -q tests/test_core.py tests/test_rotation.py tests/test_acceleration.py tests/test_kernel_review.py tests/test_sampling_curve.py tests/test_model_sensitivity.py tests/test_flight_card_schema.py tests/test_sampling.py tests/test_research.py tests/test_development_checks.py
python -m tools.v2_invariants quick.csv --profile matrix --size 20 --workers 2
```

推送和拉取请求由 [ci.yml](../.github/workflows/ci.yml) 运行快速检查及独立的非 GUI 回归。上方命令是本地复查入口，完整清单以工作流为准。Ruff F/B 检查覆盖应用、工具和测试，按文件、规则、诊断和原代码行指纹识别已登记的 213 条历史告警，任何新增告警都会失败。

改动模型时应先复算对应的数值对照并审查差异，再更新开发分支指纹。当前开发指纹与 v2.0.0 原协议独立保留，不修改旧判定。历史数据复算检查归档能否重现，包含已知失败。它和下述原生平台放行检查分别运行。

[parity.yml](../.github/workflows/parity.yml) 在 `kernel-performance-and-validation` 分支的指定路径变化时触发，也可手动运行或由其他工作流调用。该文件没有定时触发器。Windows x64、macOS arm64 和 Intel 分别逐例对照 120 个固定网格基准、记录 600 个兼容阵风伞降，各自重复 1,000 个标准阵风项目和 1,000 个混合项目，再两两比较。独立 Linux 作业检查单一几何和多构型的快速档、编译诊断量、固定网格和收敛。兼容模式的候选倍率与原 90 例回归分别记录，具体口径见[判定规则](REVIEW_PROTOCOL.md)。

[抽样曲线工作流](../.github/workflows/sampling.yml) 在指定开发分支的曲线脚本变更时按种子划为十组，也可手动运行。每组只传递重复统计量。合并时检查实际求解器、种子唯一性和前缀完整性。该实验包含 409,600 次仿真。完整命令及输出见[工具说明](../tools/README.md)。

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

按[源码安装步骤](INSTALL.md#从源码运行)建好环境，然后安装打包工具。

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

使用与目标芯片架构一致的 Python 3.12。运行 `python3.12 -m tkinter` 可检查 Tkinter 是否可用。配置好[虚拟环境](INSTALL.md#从源码运行)后运行下面的命令。

```bash
.venv/bin/python -m pip install pyinstaller==6.22.3
bash build_macos.sh
.venv/bin/python tools/smoke_package.py release/RocketFlightSimulator-macOS-*.zip
```

构建生成 `dist/RocketFlightSimulator.app` 及对应架构的 ZIP。发布流程分别在 Windows、macOS Apple 芯片和 macOS Intel 运行器上打包。每份 ZIP 都会在解压后启动应用，打开四个示例，验证四个曲线页及报告导出。同时核对文档副本、许可证和公开合成数据的导入、标定及散布流程。

默认仅做本地临时签名。正式签名需配置钥匙串中的 Developer ID Application 完整身份名（`RFS_MAC_IDENTITY`）及 notarytool 凭据配置名（`RFS_NOTARY_PROFILE`）。经授权提交 Apple 后方可运行 `bash build_macos.sh --notarize`。

该命令由 [PyInstaller](https://pyinstaller.org/en/stable/feature-notes.html#macos-binary-code-signing) 对内嵌二进制签名，再签署应用并提交 [Apple 公证](https://developer.apple.com/documentation/security/customizing-the-notarization-workflow)。只有公证被接受、票据装订和 Gatekeeper 检查通过，才会生成分发 ZIP。两平台的私钥、密码和公证凭据均留在本机。当前工作流未启用正式签名或公证。

提交内容以源码、公开示例、文档和测试为主。`.gitignore` 已忽略构建产物、虚拟环境、运行日志和本地验证输出。

## 发布版本

以 [3.1.0 放行标准](V31_RELEASE_CRITERIA.md)和[验证记录](V31_VALIDATION.md)为例，先复核冻结范围及实际提交，再核对[全量数值作业](../.github/workflows/continuous-grid.yml)、三平台计时、750 组高速开伞、预览及整包测试。3.1.0 一次完成 14,000 个不同构型，不按日期累计。原[3.0 发布标准](V3_RELEASE_CRITERIA.md)和[验收单](releases/v3.0.0-readiness.md)仅供历史追溯。

普通 `main` 推送执行开发回归。推送 `qualify-*` 或手动运行 [Desktop release](../.github/workflows/release.yml) 执行全量验收，生成安装包、测试记录和校验清单。没有写入发布页的步骤。

执行机未分配且整组测量尚未开始时，优先选择 **Re-run failed jobs**。14,000 个构型的各分片、六自由度的三平台记录都要求各组内的提交、运行 ID 和尝试轮次一致。如果只有部分分片成功或汇总需要重新执行，应在同一轮重跑需要汇合的整组任务，必要时选择 **Re-run all jobs**。无需新建提交。验收程序将整图计时文件和安装包的 SHA-256 一起写入 `launch.json`，发布前会逐项核对，不能替换成其他轮次的计时文件。

正式发布前，核对 `rocket/__init__.py`、安装链接和版本说明。将验收提交原样合入 `main`，或合入后在 `main` 运行一次完整验收。合并提交或变基产生的新 SHA 需要重新验收。记录成功运行的数字 ID。获准发布时在 `main` 手动运行 [Publish verified](../.github/workflows/publish-verified.yml)，填写 `run_id` 和 `tag`。例如 `v4.1.0rc1` 会创建预发布，不会替换 Latest。开发版本无法发布。

发布任务从[指定运行下载产物](https://github.com/actions/download-artifact/blob/v7/README.md)，要求来自本仓库的桌面验收流程，提交仍在主分支顶端。逐平台核对三份 ZIP 和各自两次 100 例自检，再从同一提交打包源码，生成 SHA256SUMS.txt。上传前再次核对主分支、标签和运行结论。缺失或过期的产物需重新验收。不要用本地构建替换通过验收的附件。
