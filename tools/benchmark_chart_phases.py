"""Profile edit-to-presentation times on either checkout, without changing GUI code."""

import argparse
import json
from pathlib import Path
from time import perf_counter
from unittest.mock import patch


def _measured_primary(project, epoch):
    # Spawn imports an unpatched desktop_jobs. Use a system-wide monotonic clock.
    from rocket.desktop_jobs import _primary

    start = perf_counter()
    result = _primary(project, epoch)
    result["_worker_times"] = start, perf_counter()
    return result


def measure(count, speed, preset="project", after_preview=False):
    import tkinter as tk
    import numpy as np
    from rocket.gui import App
    from rocket import desktop_jobs
    from rocket.plot_view import PlotRenderer

    root = tk.Tk()
    root.attributes("-alpha", 0.0)
    root.geometry("1220x790+20+20")
    app = App(root)
    app.schedule_warmup()
    rows, state = [], {}
    ready, poll = app._queue_motor_preload, app._poll_comparison
    sync, apply = app._sync_component_tree, app.apply_result
    preview = app._update_live_preview
    curves = desktop_jobs.FlightWorkers.curves
    prepare, render = PlotRenderer.prepare, PlotRenderer.render
    if preset != "project":
        app.variables["solver.rtol"].set("1e-7" if preset == "reference" else "1e-5")
        app.variables["attitude.max_step_s"].set(".01" if preset == "reference" else ".02")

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
        left, right = result.pop("_worker_times")
        state.update(
            worker_start_s=left - state["start"],
            compute_done_s=right - state["start"],
            rtol=result["project"]["solver"]["rtol"],
            step_s=result["project"]["attitude"]["max_step_s"],
            calc_path=result["flight"].get("calc_path", "unrecorded"),
            solver_id=result["flight"].get("solver_id", result["project"]["solver"]["method"]),
        )
        apply(result)
        mark("applied_s")

    def prepared(renderer):
        if (
            renderer.kind == "flight_combined"
            and renderer.result is app.result
            and app.result is not None
        ):
            mark("prepare_s")
            renderer._benchmark = state
        result = prepare(renderer)
        if getattr(renderer, "_benchmark", None) is state:
            mark("prepared_s")
        return result

    def rendered(renderer, view):
        if getattr(renderer, "_benchmark", None) is state:
            mark("render_s")
        frame = render(renderer, view)
        if getattr(renderer, "_benchmark", None) is state:
            state["render_done_s"] = perf_counter() - state["start"]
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
    root.after(120000, close)
    with (
        patch.object(desktop_jobs, "_primary", _measured_primary),
        patch.object(desktop_jobs.FlightWorkers, "curves", submit),
        patch.object(PlotRenderer, "prepare", prepared),
        patch.object(PlotRenderer, "render", rendered),
    ):
        root.mainloop()
    if len(rows) != count + 1 or any(r["reason"] or not r["process_pool"] for r in rows):
        raise RuntimeError("Incomplete chart or model comparison")
    for row in rows:
        timeline = [
            row[k + "_s"]
            for k in (
                "edit",
                "debounce_end",
                "submit",
                "worker_start",
                "compute_done",
                "returned",
                "apply",
                "applied",
                "prepare",
                "prepared",
                "render",
                "render_done",
                "curve",
            )
        ]
        if sorted(timeline) != timeline:
            raise ValueError(("Non-monotone chart timeline", row))
    return dict(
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--count", type=int, default=20)
    parser.add_argument("--speed", type=float, default=5.0)
    parser.add_argument("--preset", choices=("project", "reference", "fast"), default="project")
    parser.add_argument("--after-preview", action="store_true")
    args = parser.parse_args()
    data = measure(args.count, args.speed, args.preset, args.after_preview)
    args.output.write_text(json.dumps(data, indent=2, allow_nan=False))
    print(data["curve_p95_s"], data["sensitivity_p95_s"], data["curve_first"])
