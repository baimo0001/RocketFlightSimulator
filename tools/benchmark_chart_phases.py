"""Profile edit-to-presentation times on either checkout, without changing GUI code."""

import argparse
import hashlib
import platform
import sys
import json
from pathlib import Path
from time import perf_counter, process_time
from unittest.mock import patch


def _measured_primary(project, epoch):
    # Spawn imports an unpatched desktop_jobs. Use a system-wide monotonic clock.
    from rocket.desktop_jobs import _primary

    start = perf_counter()
    cpu = process_time()
    result = _primary(project, epoch)
    result["_worker_times"] = start, perf_counter(), process_time() - cpu
    return result


def measure(count, speed, preset="project", after_preview=False, project=None):
    import tkinter as tk
    import numpy as np
    from rocket.gui import App
    from rocket import desktop_jobs
    from rocket.plot_view import PlotCanvas, PlotRenderer

    if count < 1:
        raise ValueError("At least one warm measurement required")
    if sys.platform == "win32":
        import ctypes

        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
    root = tk.Tk()
    root.attributes("-alpha", 0.0)
    root.geometry("1220x790+20+20")
    if project is not None:
        from rocket.project import load_project

        settings = load_project(project)
        settings["attitude"]["mode"] = "B"
        settings["wind"]["speed_m_s"] = speed
        app = App(root, settings)
    else:
        app = App(root)
    app.schedule_warmup()
    rows, state = [], {}
    ready, poll = app._queue_motor_preload, app._poll_comparison
    sync, apply = app._sync_component_tree, app.apply_result
    preview = app._update_live_preview
    curves = desktop_jobs.FlightWorkers.curves
    queue_render = PlotCanvas._start_render
    prepare, render = PlotRenderer.prepare, PlotRenderer.render
    if preset != "project":
        app.variables["solver.rtol"].set("1e-7" if preset == "reference" else "1e-5")
        app.variables["attitude.max_step_s"].set(
            ".01" if preset == "reference" else ".02"
        )

    def mark(key):
        if state:
            state.setdefault(key, perf_counter() - state["start"])

    def start():
        nonlocal state
        state = dict(start=perf_counter(), edit_s=0.0)
        app.variables["wind.speed_m_s"].set(str(speed))
        app.variables["body.drag_coefficient"].set(str(0.49 + 0.001 * len(rows)))
        if app.preview_job is None:
            raise RuntimeError("No queued preview after edit")
        if not after_preview:
            mark("run_s")
            app.run()

    def synced():
        if not after_preview and app.preview_job is None:
            mark("debounce_end_s")  # App.run cancelled the pending 32 ms preview.
        sync()

    def previewed():
        mark("debounce_end_s")
        preview()
        if after_preview and state:
            mark("run_s")
            app.run()

    def submit(workers, project):
        mark("submit_s")
        a, b = curves(workers, project)
        initial = state

        def returned(_):
            initial["returned_s"] = perf_counter() - initial["start"]

        b.add_done_callback(returned)
        return a, b

    def applied(result):
        mark("apply_s")
        left, right, cpu = result.pop("_worker_times")
        state.update(
            worker_start_s=left - state["start"],
            worker_cpu_s=cpu,
            compute_done_s=right - state["start"],
            rtol=result["project"]["solver"]["rtol"],
            step_s=result["project"]["attitude"]["max_step_s"],
            calc_path=result["flight"].get("calc_path", "unrecorded"),
            solver_id=result["flight"].get(
                "solver_id", result["project"]["solver"]["method"]
            ),
        )
        apply(result)
        mark("applied_s")

    def queued(canvas):
        renderer = canvas.plot_renderer
        if (renderer.kind == "flight_combined" and app.result is not None
                and renderer.result is app.result):
            mark("render_submit_s")
        return queue_render(canvas)

    def prepared(renderer):
        if (
            renderer.kind == "flight_combined"
            and renderer.result is app.result
            and app.result is not None
        ):
            mark("prepare_s")
            renderer._benchmark = state
            state["reused"] = renderer.canvas is not None
        result = prepare(renderer)
        if getattr(renderer, "_benchmark", None) is state:
            mark("prepared_s")
            # render() now prepares lazily. Paint begins after this nested call.
            mark("render_s")
        return result

    def rendered(renderer, view):
        frame = render(renderer, view)
        if getattr(renderer, "_benchmark", None) is state:
            mark("render_done_s")
        return frame

    def done():
        if not {"curve_s", "sensitivity_s"} <= state.keys() or state.get("saved"):
            return
        state["saved"] = True
        rows.append({k: v for k, v in state.items() if k not in ("start", "saved")})
        if len(rows) <= count:
            root.after(100, start)
        else:
            app.dirty = False
            root.after(30, app._close)

    def presented(canvas):
        if getattr(canvas.plot_renderer, "_benchmark", None) is state:
            mark("curve_s")
        ready(canvas)
        done()

    def completed():
        pending = app.compare_future is not None
        poll()
        if pending and app.compare_future is None:
            info = app.result["flight"]["assessment"]["risk"]
            mark("sensitivity_s")
            state.update(reason=info["reason"], process_pool=app.workers is not None)
            done()

    def close():
        app.dirty = False
        app._close()

    def failed(kind, value, trace):
        import traceback

        traceback.print_exception(kind, value, trace)
        close()

    root.report_callback_exception = failed
    app._sync_component_tree = synced
    app._update_live_preview = previewed
    app._queue_motor_preload = presented
    app._poll_comparison = completed
    app.apply_result = applied
    root.after(1000, start)
    root.after(max(120, 15 * (count + 1)) * 1000, close)
    with (
        patch.object(desktop_jobs, "_primary", _measured_primary),
        patch.object(desktop_jobs.FlightWorkers, "curves", submit),
        patch.object(PlotCanvas, "_start_render", queued),
        patch.object(PlotRenderer, "prepare", prepared),
        patch.object(PlotRenderer, "render", rendered),
    ):
        root.mainloop()
    if len(rows) != count + 1 or any(
        r["reason"] or not r["process_pool"] for r in rows
    ):
        raise RuntimeError("Incomplete chart or model comparison")
    for row in rows:
        validate_timeline(row)
    return dict(
        phases=summarize(rows[1:]),
        platform=platform.platform(),
        python=platform.python_version(),
        input_sha256=hashlib.sha256(project.read_bytes()).hexdigest()
        if project is not None
        else None,
        speed_m_s=speed,
        preset=preset,
        preview="elapsed" if after_preview else "cancelled",
        first=rows[0],
        warm=rows[1:],
        curve_first=sum(r["curve_s"] < r["sensitivity_s"] for r in rows[1:]),
        **{
            k[:-2] + "_p95_s": float(np.percentile([r[k] for r in rows[1:]], 95))
            for k in ("curve_s", "sensitivity_s")
        },
    )


def validate_timeline(row):
    """A reused plot can render while Tk is still applying the result."""
    common = ("edit", "debounce_end", "submit", "worker_start", "compute_done", "returned", "apply")
    render = ("render_submit", "prepare", "prepared", "render", "render_done")
    # Tk cannot present a frame until both application and drawing finish.
    # Only an idle, reused plot submits work from inside apply_result().
    branches = (("applied",), render) if row["reused"] else (("applied", *render),)
    for branch in branches:
        stamps = [row[k + "_s"] for k in (*common, *branch, "curve")]
        if not all(a <= b for a, b in zip(stamps, stamps[1:], strict=False)):
            raise ValueError(("Non-monotone chart timeline", row))


def summarize(rows):
    """Per-sample elapsed intervals, never differences of unrelated percentiles."""
    import numpy as np

    boundaries = (
        ("submit", "edit", "submit"),
        ("queue", "submit", "worker_start"),
        ("compute", "worker_start", "compute_done"),
        ("transfer", "compute_done", "returned"),
        ("dispatch", "returned", "apply"),
        ("apply", "apply", "applied"),
        ("layout_queue", "render_submit", "prepare"),
        ("prepare", "prepare", "prepared"),
        ("paint", "render", "render_done"),
        ("present", "render_done", "curve"),
    )
    durations = {
        name: [row[end + "_s"] - row[start + "_s"] for row in rows]
        for name, start, end in boundaries
    }
    durations["worker_cpu"] = [row["worker_cpu_s"] for row in rows]
    durations["apply_render_overlap"] = [
        max(0., min(r["applied_s"], r["render_done_s"]) - r["prepare_s"]) for r in rows
    ]
    return {
        name: dict(
            median_s=float(np.median(values)), p95_s=float(np.percentile(values, 95))
        )
        for name, values in durations.items()
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--project",
        type=Path,
        help="Use the same input as the loaded release benchmark",
    )
    parser.add_argument("--count", type=int, default=20)
    parser.add_argument("--speed", type=float, default=5.0)
    parser.add_argument(
        "--preset", choices=("project", "reference", "fast"), default="project"
    )
    parser.add_argument("--after-preview", action="store_true")
    args = parser.parse_args()
    data = measure(
        args.count, args.speed, args.preset, args.after_preview, args.project
    )
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2, allow_nan=False)
    print(data["curve_p95_s"], data["sensitivity_p95_s"], data["curve_first"])
