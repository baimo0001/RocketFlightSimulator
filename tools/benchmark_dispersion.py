"""Measure a real Monte Carlo GUI run and its main-thread heartbeat."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
from statistics import median
import sys
from time import perf_counter, thread_time


def _fixed_trial(index, environment):
    # Compatibility with developer checkouts predating the public preset.
    from rocket.dispersion import _run_trial

    row = _run_trial(index, dict(environment, fixed_mesh=True))
    row["inputs"] = environment
    return row


def benchmark(trials, workers, output, engine="project", hidden=False, *, gust=False, project=None):
    import tkinter as tk

    if sys.platform == "win32":
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    from rocket.gui import App
    from rocket.dispersion import validate_config

    from rocket import dispersion
    from rocket.accelerator import Point

    if engine != "project" and Point is None:
        raise RuntimeError("Rebuild each checkout before timing")
    original = dispersion._run_trial
    presets = {"lsoda": "fast", "fixed": "fixed"}
    if engine == "fixed":
        from rocket.numerics import PRESETS

        if "fixed" not in PRESETS:
            if gust:
                raise RuntimeError("Gust comparison requires the public fixed preset")
            presets["fixed"] = "fast"
    root = tk.Tk()
    if hidden:
        root.attributes("-alpha", 0.0)
    if project is not None:
        app = App(root, project)
    elif gust:
        from rocket.numerics import with_preset
        from rocket.project import default_project

        p = with_preset(default_project(), "fast")
        p["wind"]["gust_enabled"] = True
        app = App(root, p)
    else:
        app = App(root)
    app.schedule_warmup()
    root.geometry("1220x790+20+20")
    # Map the owner first: mapping it after the Toplevel can obscure the
    # measured window on Windows even though its Tk callbacks still run.
    root.update()
    panel = app.open_dispersion()
    panel.window.geometry("1200x800+40+40")
    if not hidden:
        panel.lift()
    else:
        panel.window.attributes("-alpha", 0.0)
    extra = {"numerical_preset": presets[engine]} if engine in presets else {}
    panel._set_config(
        validate_config(
            dict(
                trials=trials,
                workers=workers,
                seed=20261207,
                auto_stop=False,
                **extra,
                latitude_deg=30.0,
                longitude_deg=120.0,
                risk_zones=[dict(name="示例区域", east_m=0.0, north_m=-160.0, radius_m=40.0)],
            )
        )
    )
    gaps, errors = [], []
    started = last = last_cpu = None
    intervals = []
    result = export = None
    deadline = perf_counter() + 600
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)

    def fail(kind, value, traceback):
        errors.append(str(value))
        app.dirty = False
        app._close()

    root.report_callback_exception = fail

    def begin():
        nonlocal started, last, last_cpu
        started = last = perf_counter()
        last_cpu = thread_time()
        panel.run()

    root.after(1500, begin)

    def poll():
        nonlocal last, last_cpu, result, export
        now = perf_counter()
        if started is not None and result is None:
            gaps.append((now - last) * 1000)
            cpu = thread_time()
            intervals.append(
                dict(
                    at_s=now - started,
                    wall_ms=(now - last) * 1000,
                    main_cpu_ms=(cpu - last_cpu) * 1000,
                )
            )
            last_cpu = cpu
            last = now
        if now > deadline:
            raise TimeoutError("Monte Carlo benchmark timed out")
        if panel.result is not None:
            result = panel.result
            panel.result_tabs.select(panel.plot_frames["dispersion_scatter"])
            plot = panel.plots.get("dispersion_scatter")
            if plot is not None and plot.presented is not None and export is None:
                from rocket.dispersion_report import export_dispersion

                export = app.render_executor.submit(export_dispersion, result, output / "report")
            if export is not None and export.done():
                export.result()
                rows = result["trials"]
                paths = Counter(
                    (r.get("calc_path", "unrecorded") + "/" + r.get("solver_id", "unrecorded"))
                    for r in rows
                )
                expected = {"fixed": "compiled/fixed-DOP853", "lsoda": "compiled/LSODA"}.get(engine)
                if (
                    (expected and paths != {expected: trials})
                    or len(rows) != trials
                    or any(r.get("error") for r in rows)
                ):
                    raise RuntimeError(("Incomplete run or wrong solver", paths))
                payload = json.dumps([r["inputs"] for r in rows], sort_keys=True, allow_nan=False)
                wind = result["project"]["wind"]
                if gust and (not wind["gust_enabled"] or wind["gust_fraction"] <= 0):
                    raise RuntimeError("Requested gusts are inactive")
                summary = dict(
                    engine=engine,
                    preset=result["config"].get("numerical_preset"),
                    wind=wind,
                    sampling=result["config"].get("sampling"),
                    auto_stop=result["config"].get("auto_stop"),
                    wind_speed_mean_m_s=result["config"]["wind_speed_mean_m_s"],
                    wind_speed_std_m_s=result["config"]["wind_speed_std_m_s"],
                    paths=paths,
                    input_sha256=hashlib.sha256(payload.encode()).hexdigest(),
                    solver=result["project"]["solver"],
                    attitude_step_s=result["project"]["attitude"]["max_step_s"],
                    period_retry_flights=sum(bool(r.get("period_retries")) for r in rows)
                    if expected
                    else None,
                    period_cap_flights=sum(bool(r.get("period_caps")) for r in rows)
                    if expected
                    else None,
                    version=result["version"],
                    requested=trials,
                    completed=result["completed"],
                    valid=result["summary"]["counts"]["valid_landings"],
                    workers=result["workers"],
                    compute_elapsed_s=result["elapsed_s"],
                    gui_wall_through_export_s=now - started,
                    heartbeat_target_ms=10,
                    heartbeat_max_ms=max(gaps),
                    heartbeat_median_ms=median(gaps),
                    longest_intervals=sorted(
                        intervals, key=lambda entry: entry["wall_ms"], reverse=True
                    )[:8],
                    seed=result["config"]["seed"],
                    window="1200x800",
                    tk_scaling=float(root.tk.call("tk", "scaling")),
                    ellipse=result["summary"]["ellipse"],
                )
                (output / "benchmark.json").write_text(
                    json.dumps(summary, indent=2) + "\n", encoding="utf-8"
                )
                if sys.platform == "win32" and not hidden:
                    from PIL import ImageGrab

                    win = panel.window
                    x, y = win.winfo_rootx(), win.winfo_rooty()
                    ImageGrab.grab(bbox=(x, y, x + win.winfo_width(), y + win.winfo_height())).save(
                        output / "window.png"
                    )
                print(json.dumps(summary), flush=True)
                app.dirty = False
                app._close()
                return
        elif started is not None and panel.cancel_event is None:
            raise RuntimeError(panel.status.get())
        root.after(10, poll)

    root.after(10, poll)
    if engine == "fixed" and presets["fixed"] == "fast":
        dispersion._run_trial = _fixed_trial
    try:
        root.mainloop()
    finally:
        dispersion._run_trial = original
    app.render_executor.shutdown(wait=True)
    app.preview_executor.shutdown(wait=True)
    if errors or result is None:
        raise RuntimeError(errors or "No Monte Carlo result")


if __name__ == "__main__":
    from multiprocessing import freeze_support

    freeze_support()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trials", type=int, default=1000)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--output", type=Path, default=Path("validation/dispersion-benchmark"))
    parser.add_argument(
        "--engine", choices=("project", "release", "fixed", "lsoda"), default="project"
    )
    parser.add_argument("--hidden", action="store_true")
    parser.add_argument("--gust", action="store_true", help="Enable the project's OU gust model")
    args = parser.parse_args()
    benchmark(args.trials, args.workers, args.output, args.engine, args.hidden, gust=args.gust)
