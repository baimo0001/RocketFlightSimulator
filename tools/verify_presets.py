"""Paired B-mode dispersion trials. All draws and event sequences are retained."""

import argparse
import json
import math
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from time import perf_counter

import numpy as np

from rocket.dispersion import iter_sample_inputs
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.numerics import with_preset
from rocket.project import default_project

SEED = 2026121901


def pair(item):
    i, env = item
    p = default_project()
    p["body"]["drag_model"] = "geometry"
    p["wind"].update(speed_m_s=5.0, gust_enabled=bool(i % 2))
    motor = build_motor(p)
    row = dict(index=i, gust=bool(i % 2), inputs=env)
    for name in ("reference", "fast"):
        start = perf_counter()
        f = integrate_flight(
            with_preset(p, name), motor, dict(env, skip_risk=True), retain_samples=False
        )
        row[name] = dict(
            status=f["status"],
            order=[r["event"] for r in f["events"]],
            xy=[f["east_m"], f["north_m"]],
            nfev=f["nfev"],
            seconds=perf_counter() - start,
        )
    a, b = row["reference"], row["fast"]
    row["events_match"] = (a["order"], a["status"]) == (b["order"], b["status"])
    row["distance_mm"] = (
        math.dist(a["xy"], b["xy"]) * 1000 if a["status"] == b["status"] == "landed" else None
    )
    return row


def summarize(rows):
    distances = [r["distance_mm"] for r in rows if r["distance_mm"] is not None]
    mismatches = [r["index"] for r in rows if not r["events_match"]]
    return dict(
        trials=len(rows),
        paired_landings=len(distances),
        event_mismatches=mismatches,
        p99_mm=float(np.percentile(distances, 99)) if distances else None,
        max_mm=max(distances, default=None),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    config = dict(seed=SEED, trials=1000, wind_speed_mean_m_s=5.0)
    with ProcessPoolExecutor(args.workers) as pool:
        pairs = list(pool.map(pair, enumerate(iter_sample_inputs(config))))
    overall = summarize(pairs)
    passed = (
        not overall["event_mismatches"]
        and overall["paired_landings"] == 1000
        and overall["p99_mm"] < 5.0
    )
    results = dict(
        config=config,
        overall=overall,
        passed=passed,
        calm=summarize(pairs[::2]),
        gust=summarize(pairs[1::2]),
    )
    print(results)
    args.output.write_text(json.dumps(dict(**results, rows=pairs), allow_nan=False))
    if not passed:
        raise SystemExit(1)
