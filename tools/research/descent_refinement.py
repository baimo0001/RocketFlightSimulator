"""Diagnostic only. Hold deployment state and acceleration model fixed, change the clock."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import json
import math
from pathlib import Path

import numpy as np
from rocket.recovery23 import descent
from tools.ci.compatibility import INDICES
from tools.rules_dataset import digest
from tools.v2_arch_probe import fixed_mesh
from tools.v2_invariants import fixture
from tools.v2_step_trace import model

SOURCE = Path("validation/development/review/descent_entries.json")
STEPS = (0.5, 0.25, 0.125, 0.0625, 0.03125, 0.01, 0.005)


def replay(item):
    i, entry = item["index"], item["entry"]
    dyn, end = model(dict(index=i, entry=entry, project_hash=digest(fixture(i))))
    start, *point = entry
    state = np.array([*point, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0])
    rhs = dyn.evaluate
    solution = descent(rhs, start, end, state, ["landing"], lambda: None)
    if not solution.t_events[0]:
        raise ValueError(("Missing adaptive endpoint", i))
    adaptive = solution.y[:2, -1].tolist() + [float(solution.t[-1])]
    table = {"adaptive": adaptive}
    for step in STEPS:
        try:
            endpoint = fixed_mesh(rhs, start, end, state, step)
            if not all(map(math.isfinite, endpoint)) or not start < endpoint[-1] <= end:
                raise ValueError("Invalid terminal event")
            table[str(step)] = endpoint
        except (ArithmeticError, ValueError) as exc:
            table[str(step)] = dict(error=str(exc))
    return dict(
        index=i,
        results=table,
        adaptive_vs_frozen_m=math.dist(adaptive[:2], item["adaptive_arm_xy"]),
    )


def summarize(rows):
    if [r["index"] for r in rows] != INDICES[:90]:
        raise ValueError("Wrong cohort")
    summaries = {}
    for label in ("adaptive", *map(str, STEPS[:-1])):
        errors, failures = [], []
        for row in rows:
            a, b = row["results"][label], row["results"]["0.01" if label != "0.01" else "0.005"]
            if isinstance(a, dict) or isinstance(b, dict):
                failures.append(row["index"])
                continue
            errors.append(math.dist(a[:2], b[:2]))
        data = dict(
            n=len(errors),
            failed=failures,
            above_2m=sum(x > 2 for x in errors),
            reference_s=0.005 if label == "0.01" else 0.01,
        )
        if errors:
            data.update(
                median_m=float(np.median(errors)),
                p90_m=float(np.percentile(errors, 90)),
                p95_m=float(np.percentile(errors, 95)),
                p99_m=float(np.percentile(errors, 99)),
                max_m=max(errors),
            )
        summaries[label] = data
    return dict(
        steps=summaries, adaptive_vs_frozen_max_m=max(r["adaptive_vs_frozen_m"] for r in rows)
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    with ProcessPoolExecutor(args.workers) as pool:
        rows = list(pool.map(replay, json.loads(SOURCE.read_text())))
    result = summarize(rows)
    print(result)
    args.output.write_text(json.dumps(dict(summary=result, rows=rows), indent=2, allow_nan=False))
