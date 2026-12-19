"""Independent fixed-grid check against adaptive DOP853 at rtol 1e-10."""

import argparse
import json
import math
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from time import perf_counter

import numpy as np

from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from tools.v2_invariants import fixture
from tools.rules_dataset import digest


def fixed_project(i):
    p = fixture(101000 + i, "matrix")
    p["wind"]["gust_enabled"] = bool(i % 2)
    p["attitude"]["physics"] = "standard"
    p["solver"].update(max_time_s=180.0, method="DOP853", rtol=1e-10, atol=1e-12)
    p["recovery"]["mode"] = "apogee"
    return p


def check(i):
    p = fixed_project(i)
    motor = build_motor(p)
    result = dict(
        index=i, body_hash=digest(p["body"]), project_hash=digest(p), gust=p["wind"]["gust_enabled"]
    )
    for name in ("fixed", "adaptive"):
        start = perf_counter()
        flight = integrate_flight(
            p, motor, dict(skip_risk=True, fixed_mesh=name == "fixed"), retain_samples=False
        )
        result[name] = dict(
            xy=[flight["east_m"], flight["north_m"]],
            solver_id=flight["solver_id"], calc_path=flight["calc_path"],
            period_retries=flight["period_retries"], period_caps=flight["period_caps"],
            status=flight["status"],
            order=[e["event"] for e in flight["events"]],
            seconds=perf_counter() - start,
        )
    a, b = result["fixed"], result["adaptive"]
    result["match"] = a["status"] == b["status"] == "landed" and a["order"] == b["order"]
    result["mm"] = 1000 * math.dist(a["xy"], b["xy"]) if result["match"] else None
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    with ProcessPoolExecutor(args.workers) as pool:
        rows = list(pool.map(check, range(120)))
    summary = dict(
        distinct=len({r["body_hash"] for r in rows}),
        event_failures=[r["index"] for r in rows if not r["match"]],
        max_mm=max((r["mm"] for r in rows if r["match"]), default=None),
        median_s=float(np.median([r["fixed"]["seconds"] for r in rows])),
    )
    print(summary)
    args.output.write_text(json.dumps(dict(summary=summary, rows=rows), allow_nan=False))
    if summary["distinct"] != 120 or summary["event_failures"] or summary["max_mm"] >= 1.0:
        raise SystemExit(1)
