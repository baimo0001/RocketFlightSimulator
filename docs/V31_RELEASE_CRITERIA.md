# RocketFlightSimulator 3.1.0 放行标准

2026-12-23 登记。沿用 [3.0 发布标准](V3_RELEASE_CRITERIA.md)的数值、迁移、兼容模式和整包检查。3.1.0 主线将固定网格作为批量散布默认值，单次仿真和显式档位保持原设置。**等满 14 夜再评审，不提前切换稳定版。**

## 冻结与夜间记录

版本已设为 `3.1.0`。按 [nightly_grid.fingerprint](../tools/ci/nightly_grid.py) 归一换行后的指纹为

```text
13a4efb644f438a8d8c71a62315e682534cf3266d3320b2d1ea69b86cfeab5bc
```

冻结整个 `rocket/` 目录（含版本号）、`requirements.txt`、`docs/V3_PROTOCOL.md`、`tools/build_native.py`、`tools/v2_invariants.py`、`tools/verify_diagnostics.py`、`tools/ci/fixed_gust.py` 和 `tools/ci/nightly_grid.py`。如必须修改，重新登记并从新指纹首夜计数。其他文档和计时工具的修改也要复核指纹。

- [每日作业](https://github.com/baimo0001/RocketFlightSimulator/actions/workflows/nightly-grid.yml)计划于 01:17 UTC 触发。以实际冻结参考时的 UTC 日期为准。核对 `main` 上首轮定时作业最终成功，再读 `nightly-report` 的 `night.json` 和 `streak.json`。[RC1 的 12 月 23 日记录](https://github.com/baimo0001/RocketFlightSimulator/actions/runs/51202879798)单列，不拼接。
- 按[原协议](V3_PROTOCOL.md)，每夜 Apple Silicon 冻结 1,000 例自适应 DOP853 参考，三平台分别对照参考并两两比较，六组均为 1,000 例、零失败。要求连续 14 个不同 UTC 日期、14,000 个不同构型、`clean_nights=14`、`unique_cases=14000` 和 `eligible_for_review=true`。重算报告摘要及连续计数。缺夜、同日重复、失败、重跑和指纹变化不得拼接。手动、本地和推送作业不补夜。
- 若 2026-12-24 开始且连续达标，2027-01-06 UTC 满 14 夜。最早 1 月 7 日 UTC 评审后发布。任一门槛未过则顺延，稳定版保留 3.0.0。

正式发布作业在只读权限下[重新核对夜测](../tools/ci/release_nights.py)。从 GitHub 取得最近 15 次定时运行，用额外一条检查起始日重复，将作业编号、提交和日期与原始报告逐一配对，按待发源码指纹重算连续夜数。最后一份必须是 UTC 当天或前一天的报告，且与存档计数一致。只有构建和测试的 `qualify-*` 分支可以先行验包。

## 三平台和专项检查

1. 对同一候选提交执行开发检查及[桌面构建和验收](../.github/workflows/release.yml)。Windows x64、macOS arm64、macOS x86_64 的原生回归、适用 GUI、16 项工程矩阵、固定网格专项、跨平台配对、迁移、打包和独立解压检查均须通过。列出跳过项与原因。每包两次 100 例自检均通过且输出逐字节一致。OpenRocket 23.09 保留实验定位，沿用原时间判据和无退化要求，公开超限情况。
2. 三平台各自通过[高速开伞 750 例](../tools/ci/recovery_grid.py)，逐行核对回退选择、状态和事件顺序。RC1 基线回退 411/750，变化须查明。回退和紧对照使用同一 LSODA 设置，不能据此宣称独立求解器验证。保留两种抽查和整次回退。
3. Windows 用[真实并发编辑](../tools/research/interactive31.py)正反序复测。首次单列，每档 20 次热编辑，记录预览返回、完整结果返回和实际显示。只允许完整结果先到时跳过粗图。空预览、异常、未完成、预览先到却未显示均需排查。回归测试还须证实已取消的旧结果不会显示。
4. 任何具体加速倍数均须有[同机 9 组交替计时](GUST_TIMING.md)支撑。三平台分别运行，每个报告构型独立做 9 组，每组依次为快速、固定、固定、快速。每批 1,000 次、4 进程、种子 20261207，关闭提前停止。固定档含 10 次半步和 2 次紧 LSODA 抽查。逐批核对输入、求解器、计算路径、回退、落点重复性和导出。以两次快速用时之和除以两次固定用时之和，分别报告工作进程 CPU 和 Tk 提交至导出完成墙钟的 9 组中位数。按整组有放回重抽 10,000 次，种子 20261207，取 2.5% 和 97.5% 分位。缺合格证据就删除相应倍数，不沿用开发期短计时。

## 交付与范围

确认 `main` 与放行提交一致，复核 README、更新记录、[版本说明](releases/v3.1.0.md)和离线手册，再通过正式发布流程创建 `v3.1.0`。发布后检查标签、Latest、三个桌面包、Source ZIP 与 `SHA256SUMS.txt`。从公开地址完整下载，核对哈希、ZIP 完整性、架构、版本、三个独立验包摘要及源码与 `git archive` 的逐文件一致性。披露签名和公证状态。

NDRT 仅作[个案诊断](NDRT_RESPONSE.md)。保留公开 CdA 和现有充气设置。约 10 s 的拟合量不写入默认值。索取原始记录、独立实飞盲测和局部自适应细分留待 3.2。
