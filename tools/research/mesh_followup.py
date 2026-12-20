"""Prospective compatibility grid comparison. No changes to the product solver."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from itertools import combinations
import json
import math
from pathlib import Path
import platform
from statistics import median
from time import perf_counter

from rocket.kernel import _Flight
from rocket.motor import build_motor
from rocket.project import validate_project
from tools.ci.paired_platforms import PLATFORMS
from tools.rules_dataset import digest
from tools.v2_invariants import fixture
from tools.verify_diagnostics import compare, snapshot
from tools.verify_mesh import project as original

INDICES = list(range(140, 220))
METHODS = ("reference", "original", "candidate")
LIMITS = {"boost": 0.000125, "coast": 0.00025, "delay": 0.00025}
SYSTEMS = {
    "Windows-x64": ("Windows", "AMD64"),
    "macOS-arm64": ("Darwin", "arm64"),
    "macOS-x86_64": ("Darwin", "x86_64"),
}


def project(index):
    if index not in INDICES:
        raise ValueError("Outside the declared cohort")
    p = fixture(202000 + index, "matrix")
    p["solver"].update(max_time_s=180.0, method="DOP853", rtol=1e-10, atol=1e-12)
    p["attitude"]["physics"] = "openrocket23"
    p["wind"]["gust_enabled"] = bool(index % 2)
    p["recovery"].update(mode="apogee", delay_s=0.5)
    validate_project(p)
    if index < 160 and p != original(index)[1]:
        raise ValueError("Changed historical project")
    return p


class Trial(_Flight):
    """Only tighten pre-deployment step ceilings. Retain the common period and event logic."""

    def integrate(
        self, rhs, target, phase, on_rail, functions, names, step, rtol, atol
    ):
        if self.policy == "candidate" and phase in LIMITS:
            step = min(step, LIMITS[phase])
        sol = super().integrate(
            rhs, target, phase, on_rail, functions, names, step, rtol, atol
        )
        if phase in LIMITS:
            maximum = max(
                (float(b - a) for a, b in zip(sol.t[:-1], sol.t[1:], strict=True)),
                default=0.0,
            )
            self.maxima[phase] = max(self.maxima.get(phase, 0.0), maximum)
        return sol


def simulate(p, motor, policy):
    if policy not in METHODS:
        raise ValueError(policy)
    start = perf_counter()
    run = Trial(p, motor, {"skip_risk": True}, None, None, None, False, False, False)
    if not run.fast:
        raise ValueError("Compiled extension required")
    run.fixed = policy != "reference"
    run.policy = policy
    run.maxima = {}
    status = run.advance(False)
    f = snapshot(run.result(status, None))
    f.update(
        policy=policy,
        seconds=perf_counter() - start,
        nfev=run.nfev,
        max_steps_s=run.maxima,
    )
    return f


def measure(index):
    p = project(index)
    m = build_motor(p)
    row = dict(
        index=index,
        project_hash=digest(p),
        body_hash=digest(p["body"]),
        gust=p["wind"]["gust_enabled"],
        rail_m=p["launch"]["rail_length_m"],
    )
    start = index % 3
    for policy in METHODS[start:] + METHODS[:start]:
        row[policy] = simulate(p, m, policy)
    return row


def validate(rows):
    if [r["index"] for r in rows] != INDICES or len(
        {r["body_hash"] for r in rows}
    ) != 80:
        raise ValueError("Missing or duplicate case")
    for r in rows:
        p = project(r["index"])
        if (r["project_hash"], r["body_hash"], r["gust"], r["rail_m"]) != (
            digest(p),
            digest(p["body"]),
            p["wind"]["gust_enabled"],
            p["launch"]["rail_length_m"],
        ):
            raise ValueError("Project drift")
        for method in METHODS:
            f = r[method]
            expected = (
                "DOP853" if method == "reference" else "fixed-DOP853"
            ) + "+descent23"
            if (
                (f["policy"], f["calc_path"], f["solver_id"], f["status"])
                != (method, "compiled", expected, "landed")
                or "deployment" not in f["events"]
                or f["events"][-1] != "landing"
            ):
                raise ValueError((r["index"], method, "Unexpected numerical path"))
            if len(f["times_s"]) != len(f["events"]) or len(f["xy"]) != 2:
                raise ValueError("Incomplete output")
            if method == "candidate" and (
                not f["max_steps_s"]
                or any(
                    not 0 < s <= LIMITS[k] + 1.0e-12
                    for k, s in f["max_steps_s"].items()
                )
            ):
                raise ValueError("Invalid fixed step")
    json.dumps(rows, allow_nan=False)


def difference(a, b):
    if (
        a["events"] != b["events"]
        or a["status"] != b["status"]
        or a["status"] != "landed"
    ):
        raise ValueError("Event sequence or status changed")
    d = 1000 * math.dist(a["xy"], b["xy"])
    h = 1000 * abs(a["metrics"]["apogee_m"] - b["metrics"]["apogee_m"])
    times = [1000 * abs(x - y) for x, y in zip(a["times_s"], b["times_s"], strict=True)]
    if not all(math.isfinite(v) for v in (d, h, *times)):
        raise ValueError("Invalid endpoint")
    changed = a["flags"] != b["flags"] or a["decisions"] != b["decisions"]
    return dict(
        horizontal_mm=d,
        apogee_mm=h,
        event_ms=times,
        changed=changed,
        passed=d < 1.0 and h <= 1.0 and max(times) <= 1.0 and not changed,
    )


def group(rows, method):
    diffs = [
        dict(index=r["index"], **difference(r["reference"], r[method])) for r in rows
    ]
    stats = compare(rows, method)
    return dict(
        n=len(rows),
        max_mm=stats["landing_mm"]["maximum"],
        p99_mm=stats["landing_mm"]["p99"],
        max_apogee_mm=max(d["apogee_mm"] for d in diffs),
        max_event_ms=max(max(d["event_ms"]) for d in diffs),
        failures=[d["index"] for d in diffs if not d["passed"]],
        flips=[d["index"] for d in diffs if d["changed"]],
        caps=sum(r[method]["period_caps"] > 0 for r in rows),
        retries=stats["period_retry_flights"],
        median_s=median(r[method]["seconds"] for r in rows),
        median_nfev=median(r[method]["nfev"] for r in rows),
        deltas=diffs,
    )


def groups(rows, method):
    return {
        "original_20": group(rows[:20], method),
        "additional_60": group(rows[20:], method),
    }


def analyze(rows):
    validate(rows)
    return {k: groups(rows, k) for k in METHODS[1:]}


def collect(folder):
    sources, reports, pairs = {}, {}, {}
    for name in PLATFORMS:
        data = json.loads((folder / (name + ".json")).read_bytes())
        if (data["system"], data["arch"]) != SYSTEMS[name]:
            raise ValueError(name)
        rows = data["rows"]
        sources[name] = rows
        reports[name] = analyze(rows)
    for a, b in combinations(PLATFORMS, 2):
        rows = [
            dict(index=x["index"], reference=x["candidate"], candidate=y["candidate"])
            for x, y in zip(sources[a], sources[b], strict=True)
        ]
        pairs[a + "/" + b] = groups(rows, "candidate")
    checks = {k: x["candidate"] for k, x in reports.items()} | pairs
    failures = [
        [name, key, group["failures"]]
        for name, record in checks.items()
        for key, group in record.items()
        if group["failures"]
    ]
    return dict(platforms=reports, pairs=pairs, failures=failures)


def compact(results):
    return {
        k: {q: v for q, v in g.items() if q != "deltas"} for k, g in results.items()
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument("--workers", type=int, default=3)
    cli.add_argument("--collect", type=Path)
    args = cli.parse_args()
    if args.collect:
        data = collect(args.collect)
        print("Candidate violations", data["failures"])
    else:
        with ProcessPoolExecutor(args.workers) as pool:
            rows = list(pool.map(measure, INDICES))
        data = dict(system=platform.system(), arch=platform.machine(), rows=rows)
        args.output.write_text(json.dumps(data, allow_nan=False))
        for name, stats in analyze(rows).items():
            print(name, compact(stats))
    args.output.write_text(json.dumps(data, allow_nan=False))
    if args.collect and data["failures"]:
        raise SystemExit("Candidate outside the original limits")
