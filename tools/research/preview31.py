"""Time the two desktop futures and the Tk poll, without changing the application."""

from collections import Counter
from concurrent.futures import Future
from time import perf_counter, process_time
from unittest.mock import patch

import numpy as np

from rocket import desktop_jobs


def measure(kind, project, epoch, queued):
    start = perf_counter()
    cpu = process_time()
    function = desktop_jobs._preview if kind == "preview" else desktop_jobs._primary
    try:
        value = function(project, epoch)
        outcome = "empty" if value is None else "ready"
    except Exception as exc:
        if kind == "primary":
            raise
        outcome, value = type(exc).__name__, None
    return value, dict(
        queue_s=start - queued,
        cpu_s=process_time() - cpu,
        wall_s=perf_counter() - start,
        outcome=outcome,
    )


def instrument(row):
    def curves(workers, project):
        workers.cancel()
        epoch = workers.epoch.value
        timings = row()["futures"] = {}
        start = perf_counter()

        def submit(kind):
            future = Future()

            def arrived(job):
                try:
                    value, info = job.result()
                    timings[kind] = dict(info, received_s=perf_counter() - start)
                    if not future.cancelled():
                        future.set_result(value)
                except Exception as exc:
                    if not future.cancelled():
                        future.set_exception(exc)

            workers.pool.submit(measure, kind, project, epoch, start).add_done_callback(
                arrived
            )
            return future

        return submit("preview"), submit("primary")

    return patch.object(desktop_jobs.FlightWorkers, "curves", curves)


def profile(rows):
    reasons = Counter()
    samples = []
    for r in rows:
        futures = r.get("futures", {})
        if "primary" not in futures:
            raise ValueError("Missing primary timings")
        if "preview" not in futures:
            reasons["unfinished"] += 1
            continue
        preview = futures["preview"]
        samples.append(preview)
        if "preview" in r:
            reasons["shown"] += 1
        elif preview["outcome"] != "ready":
            reasons[preview["outcome"]] += 1
        elif preview["received_s"] >= futures["primary"]["received_s"]:
            reasons["primary_first"] += 1
        else:
            reasons["both_before_poll"] += 1
    return dict(
        counts=reasons,
        preview_median_s={
            k: float(np.median([r[k] for r in samples])) if samples else None
            for k in ("queue_s", "cpu_s", "wall_s", "received_s")
        },
    )
