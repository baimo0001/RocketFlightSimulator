# 1.2.1 桌面性能与发布计划

[研究索引](../../RESEARCH.md) · [1.2.1 正式说明](../../releases/v1.2.1.md) · [后续重绘分析](../../plans/2026-12-02-ui-paint-latency.md)

下列勾选状态保留当时进度。正式交付范围见版本说明。

## Desktop performance and release plan

**Goal:** Improve desktop responsiveness and publish verified Windows x64, macOS x86_64 and macOS arm64 builds as v1.2.1.

**Architecture:** Keep the existing Tkinter application, numerical models and file formats. Measure the inherited branch against v1.2.0, move expensive preparation off the event loop, reuse completed plot frames and coalesce obsolete work. Use the existing native GitHub Actions matrix for packaging and executable smoke tests.

**Tech Stack:** Python 3.10 on Windows, Python 3.12 on macOS, Tkinter, NumPy, SciPy, Matplotlib Agg, Pillow, PyInstaller, GitHub Actions.

The measurements cover the first motor plot and overall interaction time.

## Global Constraints

- Version 1.2.1; three native architecture packages, source ZIP and SHA256SUMS.txt.
- All Tk calls and Tk object destruction belong to the main thread. Serialize Matplotlib rendering and export on one worker.
- Keep existing solver behavior and project/report data, plot navigation, SVG export and high DPI support.
- Publish only after all three native build and smoke-test jobs pass.

## Review Focus

- Immediately switch to the motor page while preloading is incomplete; eventual frame must match current size and data.
- Change result, window size or DPI while drawing; no stale frame may replace the current one.
- Close during preview, render or export; no callback into a destroyed interpreter or Tk destruction on a worker.
- Repeated resizing and tab switching must retain the old image and avoid excess calculation.
- Release tag, version, published source and three executable assets must refer to the same final commit.

### Task 1: Profile and finish the inherited UI changes

**Files:** rocket/gui.py, rocket/plot_view.py, `app.py`, tests/test_gui.py, tests/test_delivery.py; diagnostic files under ignored validation/.

**Interfaces:** App owns Tk state and background futures; PlotRenderer owns its Agg figure; PlotCanvas presents completed frames and forwards navigation state.

- [x] Inspect the inherited changes and run inherited tests and one baseline/candidate desktop measurement.
- [x] Trace native redraw, rendering, first motor size and Tk lifecycle failures with diagnostic timing.
- [x] Add focused failing regressions for confirmed failure modes before changing production code; observe failures.
- [x] Implement the smallest fixes and measured optimizations; run focused tests and the full regression suite.
- [x] Repeat alternating fresh-process benchmarks; retain raw output and report medians and limits honestly.

Expected: python -m tools.ci_tests succeeds without Tk callback/destructor errors; output curves and navigation remain correct; startup and motor first-open improve and remaining lag is measured.

### Task 2: Validate and prepare release

**Files:** docs/releases/v1.2.1.md, docs/DEVELOPMENT.md, tools/performance benchmark if reusable; existing build scripts and workflow only if required.

**Interfaces:** Existing build workflow consumes rocket.__version__ and release notes, generates native ZIPs and runs tools/smoke_package.py on each one.

- [ ] Run regression suite, `validate_matrix.py`, source CLI and local Windows package launch/report smoke tests.
- [x] Record final benchmark methodology/results and release notes; independently review the complete diff and fix material findings with regressions.
- [ ] Commit final source and push the release branch; inspect all native CI results and correct confirmed failures.

Expected: tests and 16-case numerical matrix pass; three native runners pass their regression and extracted-package tests on the final commit.

### Task 3: Publish and verify

**Files:** Final git refs and GitHub release assets; synchronize the main workspace source with the published source.

- [ ] Fast-forward main to the verified final commit, push v1.2.1, and wait for native build/publish jobs.
- [ ] Verify the public release has all three packages, source ZIP, checksums, correct tag and version.
- [ ] Download final assets, check SHA-256 and architecture evidence, retain local delivery files and report links.

Expected: published v1.2.1 downloads are accessible and their checksums match the published manifest.
