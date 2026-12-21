"""Measure the prescribed gusty deployment subset on a larger, deterministic cohort."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from itertools import combinations
import json
import math
from pathlib import Path
import platform

import numpy as np

from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from tools.ci.paired_platforms import PLATFORMS
from tools.rules_dataset import digest
from tools.v2_invariants import fixture

REFERENCE = Path("validation/development/openrocket_perturbation.json")
FACTOR = 1.25
# First 90 are the unchanged historical sample, then 510 additional eligible cases.
INDICES = [i for i in range(3, 8000, 10) if i % 17 and i % 23][:600]


def capture(i):
    p = fixture(i)
    if p["attitude"]["physics"] != "openrocket23" or not p["wind"]["gust_enabled"]:
        raise ValueError("Wrong profile")
    f = integrate_flight(p, build_motor(p), dict(skip_risk=True), retain_samples=False)
    if (f["solver_id"], f["calc_path"], f["status"]) != ("LSODA+descent23", "compiled", "landed"):
        raise ValueError((i, f["calc_path"], f["solver_id"], f["status"]))
    return dict(
        index=i,
        project_hash=digest(p),
        order=[e["event"] for e in f["events"]],
        status=f["status"],
        xy=[f["east_m"], f["north_m"]],
        time_s=f["summary"]["flight_time_s"],
        apogee_m=f["summary"]["apogee_m"],
        solver_id=f["solver_id"],
        calc_path=f["calc_path"],
    )


def quantiles(values):
    values = np.asarray(values)
    if not np.isfinite(values).all():
        raise ValueError("Non-finite endpoint error")
    levels = (90, 95, 99)
    rng = np.random.default_rng(2026122002)
    # Each resampling unit is one paired input. Keep the upper tail distinct from the maximum.
    boots = np.concatenate(
        [np.percentile(rng.choice(values, (200, len(values))), levels, axis=1) for _ in range(25)],
        axis=1,
    )
    return dict(
        n=len(values),
        maximum=float(values.max()),
        **{f"p{q}": float(np.percentile(values, q)) for q in levels},
        bootstrap95={
            f"p{q}": np.percentile(boots[j], [2.5, 97.5]).tolist() for j, q in enumerate(levels)
        },
    )


def paired(a, b):
    if any([r["index"] for r in side] != INDICES for side in (a, b)):
        raise ValueError("Missing, duplicate or reordered case")
    distances, times = [], []
    for x, y in zip(a, b, strict=True):
        if (
            any(x[k] != y[k] for k in ("project_hash", "status", "order", "solver_id", "calc_path"))
            or x["status"] != "landed"
            or "deployment" not in x["order"]
            or x["solver_id"] != "LSODA+descent23"
            or x["calc_path"] != "compiled"
            or not abs(x["apogee_m"] - y["apogee_m"]) <= 0.001
            or len(x["xy"]) != 2
            or len(y["xy"]) != 2
        ):
            raise ValueError(("Changed project, solver, event or apogee", x["index"]))
        distances.append(math.dist(x["xy"], y["xy"]))
        times.append(abs(x["time_s"] - y["time_s"]))
    ref = json.loads(REFERENCE.read_text())["summary"]

    def compare(start):
        d = quantiles(distances[start:])
        ratios = dict(p99=d["p99"] / ref["p99_m"], maximum=d["maximum"] / ref["max_m"])
        return dict(
            horizontal_m=d,
            time_s=quantiles(times[start:]),
            reference_ratio=ratios,
            within_candidate=max(ratios.values()) <= FACTOR,
        )

    return dict(all_600=compare(0), new_510=compare(90))


def collect(folder):
    records = {}
    fixed = {}
    for name in PLATFORMS:
        root = folder / ("parity-" + name)
        capture_data = json.loads((root / "compat600.json").read_text())
        records[name] = capture_data["rows"]
        data = json.loads((root / "fixed.json").read_text())
        expected = {
            "macOS-arm64": ("Darwin", "arm64"),
            "macOS-x86_64": ("Darwin", "x86_64"),
            "Windows-x64": ("Windows", "AMD64"),
        }[name]
        if any((result["system"], result["arch"]) != expected for result in (data, capture_data)):
            raise ValueError(("Unexpected native platform", name))
        diff = data["comparison"]
        if len(data["rows"]) != 120 or len(diff["deltas"]) != 120 or diff["violations"]:
            raise ValueError(("Missing or failed fixed baseline", name))
        fixed[name] = dict(
            arch=data["arch"],
            system=data["system"],
            **{k: v for k, v in diff.items() if k != "deltas"},
        )
    return dict(
        fixed=fixed,
        reference_factor=FACTOR,
        pairs={x + "/" + y: paired(records[x], records[y]) for x, y in combinations(PLATFORMS, 2)},
    )


def release_failures(result):
    """Keep the historical checks and enforce 1 mm / 1 ms on all 600 endpoints."""
    failures = []
    for a, b in combinations(PLATFORMS, 2):
        name = a + "/" + b
        pair = result["pairs"][name]
        for cohort, count in (("all_600", 600), ("new_510", 510)):
            group = pair[cohort]
            if not group["within_candidate"]:
                failures.append([name, cohort, "reference_ratio"])
            for metric in ("horizontal_m", "time_s"):
                data = group[metric]
                if data["n"] != count or not 0 <= data["maximum"] <= 0.001:
                    failures.append([name, cohort, metric])
    return failures


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--collect", type=Path)
    args = parser.parse_args()
    if args.collect:
        result = collect(args.collect)
        result["release_failures"] = release_failures(result)
        print("PLATFORM_REPORT", json.dumps(result, allow_nan=False))
    else:
        with ProcessPoolExecutor(args.workers) as pool:
            rows = list(pool.map(capture, INDICES))
        result = dict(system=platform.system(), arch=platform.machine(), rows=rows)
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False))
    if args.collect and result["release_failures"]:
        raise SystemExit("Compatibility release limits exceeded")
