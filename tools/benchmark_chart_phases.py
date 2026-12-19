"""Measure the visible nominal curve and completed model sensitivity separately."""

import argparse
import json
from pathlib import Path
from time import perf_counter


def measure(count, speed):
    import tkinter as tk
    import numpy as np
    from rocket.gui import App

    root = tk.Tk()
    root.attributes("-alpha", 0.0)
    app = App(root)
    app.schedule_warmup()
    rows = []
    current = {}
    started = 0.0
    show = app._queue_motor_preload
    poll = app._poll_comparison

    def start():
        nonlocal started
        current.clear()
        started = perf_counter()
        app.variables["wind.speed_m_s"].set(str(speed))
        app.variables["body.drag_coefficient"].set(str(0.49 + 0.001 * len(rows)))
        app.run()

    def done():
        if not {"curve_s", "sensitivity_s"} <= current.keys():
            return
        rows.append(current.copy())
        if len(rows) <= count:
            root.after(100, start)
        else:
            app.dirty = False
            root.after(30, app._close)

    def presented(canvas):
        show(canvas)
        if started and "curve_s" not in current:
            current["curve_s"] = perf_counter() - started
            done()

    def completed():
        pending = app.compare_future is not None
        poll()
        if pending and app.compare_future is None:
            info = app.result["flight"]["assessment"]["risk"]
            current.update(
                sensitivity_s=perf_counter() - started,
                reason=info["reason"],
                process_pool=app.workers is not None,
            )
            done()

    def close():
        app.dirty = False
        app._close()

    def failed(kind, value, trace):
        import traceback

        traceback.print_exception(kind, value, trace)
        close()

    root.report_callback_exception = failed
    app._queue_motor_preload = presented
    app._poll_comparison = completed
    root.after(800, start)
    root.after(120000, close)
    root.mainloop()
    if len(rows) != count + 1 or any(r["reason"] for r in rows):
        raise RuntimeError("Incomplete plot or comparison")
    return dict(
        speed_m_s=speed,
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
    args = parser.parse_args()
    data = measure(args.count, args.speed)
    args.output.write_text(json.dumps(data, indent=2))
    print(data["curve_p95_s"], data["sensitivity_p95_s"], data["curve_first"])
