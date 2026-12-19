"""Isolate the step-size feedback with the 90 frozen recovery entries, not a new cohort."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import json
import math
from pathlib import Path

import numpy as np

from rocket.accelerator import bind
from rocket.recovery23 import descent
from tools.ci.gust_clock import FROZEN, endpoint
from tools.rules_dataset import digest
from tools.v2_entry_perturbation import perturbations
from tools.v2_invariants import fixture
from tools.v2_step_trace import model


def replay_clock(rhs, state, schedule):
    """Reuse only the unperturbed times. Recompute forces and landing on the perturbed state."""
    y = state.copy()
    for step in schedule:
        t, dt = step["time_s"], step["dt_s"]
        a = np.asarray(rhs(t, y)[3:6])
        if step["branch"] == "landing":
            root = math.sqrt(max(0.0, y[5] ** 2 - 2 * a[2] * y[2]))
            dt = 2 * y[2] / (root - y[5])
            return [*(y[:2] + dt * (y[3:5] + 0.5 * dt * a[:2])).tolist(), t + dt]
        y[:3] += dt * (y[3:6] + 0.5 * dt * a)
        y[3:6] += dt * a
        if y[2] <= 0:
            raise ValueError("Unexpected early landing in controlled replay")
    raise ValueError("Missing landing in recorded schedule")


def changed_acceleration(rhs, start):
    # Change one evaluation only, by a single representable increment per component.
    def evaluate(t, y):
        out = rhs(t, y)
        if t != start:
            return out
        return (*out[:3], *(math.nextafter(x, math.inf) for x in out[3:6]), *out[6:])

    return evaluate


def case(inputs):
    item, reference = inputs
    i = item["index"]
    if i != reference["index"]:
        raise ValueError("Mismatched archive")
    p = fixture(i)
    dyn, end = model(dict(index=i, entry=item["entry"], project_hash=digest(p)))
    rhs = bind(dyn, False)
    start, *initial = item["entry"]
    y = np.array([*initial, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0])
    new = dict(gust_step_s=dyn.models.wind.step, max_step_s=p["solver"]["max_step_s"])

    def run(z, force=rhs, trace=None, **options):
        return endpoint(
            descent(force, start, end, z, ["landing"], lambda: None, trace=trace, **options)
        )

    trace = []
    baseline = run(y, trace=trace)
    if replay_clock(rhs, y, trace) != baseline:
        raise ValueError("Zero control did not reproduce this platform's old endpoint")
    corrected = run(y, **new)

    def difference(a, b):
        return [math.dist(a[:2], b[:2]), abs(a[2] - b[2])]

    variants = []
    for move in perturbations(i):
        shifted = y.copy()
        shifted[:3] += move
        variants.append(
            dict(
                old=difference(run(shifted), baseline),
                held_clock=difference(replay_clock(rhs, shifted, trace), baseline),
                new=difference(run(shifted, **new), corrected),
            )
        )
    change = changed_acceleration(rhs, start)
    before = rhs(start, y)[3:6]
    after = change(start, y)[3:6]
    moved = []
    ulp = difference(run(y, force=change, trace=moved), baseline)
    first = next(
        (j for j, (a, b) in enumerate(zip(trace, moved, strict=False)) if a["dt_s"] != b["dt_s"]),
        None,
    )
    point = y.copy()
    point[2] += 4e-7
    shifted_log = []
    shifted = run(point, trace=shifted_log)
    milestones = []
    for threshold in (0.0, 1.0e-9, 1.0e-6, 0.001, 0.1):
        match = next(
            (
                (j, a, b)
                for j, (a, b) in enumerate(zip(trace, shifted_log, strict=False))
                if abs(a["dt_s"] - b["dt_s"]) > threshold
            ),
            None,
        )
        if match is not None:
            j, a, b = match
            milestones.append(dict(threshold_s=threshold, step=j, base=a, changed=b))
    fine = reference["results"]["0.005"]
    return dict(
        index=i,
        variants=variants,
        increment=dict(
            acceleration_delta=math.dist(before, after),
            first_dt_difference=first,
            old=ulp,
            held_clock=difference(replay_clock(change, y, trace), baseline),
            new=difference(run(y, force=change, **new), corrected),
        ),
        vertical=dict(
            old=difference(shifted, baseline),
            held_clock=difference(replay_clock(rhs, point, trace), baseline),
            new=difference(run(point, **new), corrected),
            milestones=milestones,
        ),
        fine_mesh=dict(old=difference(baseline, fine), new=difference(corrected, fine)),
    )


def summarize(rows):
    if len(rows) != 90 or any(len(r["variants"]) != 32 for r in rows):
        raise ValueError("Missing case or perturbation")

    def describe(a):
        return dict(
            n=len(a),
            above_1mm_or_1ms=sum(float(x) > 0.001 for x in a),
            median=float(np.median(a)),
            p99=float(np.percentile(a, 99)),
            maximum=float(max(a)),
        )

    def summary(samples):
        return {
            method: dict(
                horizontal_m=describe([s[method][0] for s in samples]),
                time_s=describe([s[method][1] for s in samples]),
            )
            for method in ("old", "held_clock", "new")
            if method in samples[0]
        }

    return dict(
        variants=summary([v for row in rows for v in row["variants"]]),
        initial_acceleration=summary([r["increment"] for r in rows]),
        vertical=summary([r["vertical"] for r in rows]),
        fine_mesh=summary([r["fine_mesh"] for r in rows]),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    items = json.loads(FROZEN.read_bytes())
    ref = json.loads((FROZEN.parent / "descent.json").read_bytes())["rows"]
    with ProcessPoolExecutor(args.workers) as pool:
        rows = list(pool.map(case, zip(items, ref, strict=True)))
    result = summarize(rows)
    args.output.write_text(json.dumps(dict(summary=result, rows=rows), allow_nan=False))
    print(json.dumps(result))
