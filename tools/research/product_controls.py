"""Recheck production comparisons against the previous experiments, without refitting."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import json
import math
from pathlib import Path

from rocket.model_sensitivity import evaluate, short_rail_power
from rocket.grid_check import GridChecks, selected, reference_selected
from rocket.motor import build_motor
from rocket.kernel import integrate_flight
from rocket.numerics import with_preset
from tools.research import wind_ramp as wind
from tools.research.gust_timing import read_export
from tools.research.review21 import DATA, read
from tools.rules_dataset import digest


def compare_wind(row):
    i = row["index"]
    p = wind.fixed_project(i) if i < 120 else wind.project(i)
    if not short_rail_power(p, {}):
        return []
    records = []
    for name in ("fast", "fixed"):
        q = with_preset(
            dict(p, solver=dict(p["solver"], method="LSODA", atol=1e-9)), name
        )
        motor = build_motor(q)
        f = integrate_flight(q, motor, {"skip_risk": True}, retain_samples=False)
        if f["calc_path"] != "compiled" or f["solver_id"] != q["solver"]["method"]:
            raise ValueError("Unexpected solver", i, name)
        actual = evaluate(q, motor, {}, f, comparison="near_ground")["near_ground"]
        a, b = (wind.run_at(row, h, name) for h in (0.0, 0.3))
        expected = math.dist(a["xy"], b["xy"])
        records.append(
            dict(
                index=i,
                rail_m=row["rail"],
                solver=name,
                primary_unchanged=[f["east_m"], f["north_m"]] == a["xy"],
                expected_m=expected,
                measured_m=actual["distance_m"],
            )
        )
    return records


def wind_checks(workers):
    baseline = read(DATA / "wind.json.gz")
    wind.summarize(baseline)
    rows = baseline[:420]
    expected = [
        (r["index"], name)
        for r in rows
        if r["wind"] == "power" and r["rail"] < 0.5
        for name in ("fast", "fixed")
    ]
    with ProcessPoolExecutor(workers) as pool:
        seen = [
            r for group in pool.map(compare_wind, rows, chunksize=10) for r in group
        ]
    if [(r["index"], r["solver"]) for r in seen] != expected or len(seen) != 40:
        raise ValueError("Unexpected short-rail cohort")
    if any(
        not r["primary_unchanged"] or r["measured_m"] != r["expected_m"] for r in seen
    ):
        raise ValueError("Production wind comparison differs from archive", seen)
    return seen


def grid_checks(folder):
    row, points = read_export(folder, "fixed", 1000)
    archived = next(r for r in read(DATA / "cpu.json.gz") if r["engine"] == "fixed")
    if digest(points) != archived["points_sha256"] or any(
        row[k] != archived[k] for k in ("physical_sha256", "input_sha256", "paths")
    ):
        raise ValueError("Different inputs, solver or primary endpoints")
    report = json.loads((folder / "report/result.json").read_bytes())
    checks = {
        r["index"]: r["grid_check"] for r in report["trials"] if "grid_check" in r
    }
    summary = report["summary"]["grid_check"]
    if len(checks) != 10 or [(i - 1) // 100 for i in checks] != list(range(10)):
        raise ValueError("Incomplete sample")
    review = GridChecks()
    reference = GridChecks(reference=True)
    dual = "reference_check" in report["summary"]
    for trial in report["trials"]:
        i = trial["index"]
        if selected(report["config"], i) != (i in checks):
            raise ValueError("Wrong trial", i)
        review.add(trial)
        if dual:
            if reference_selected(report["config"], i) != ("reference_check" in trial):
                raise ValueError("Wrong LSODA sample", i)
            reference.add(trial)
    if review.summary() != summary:
        raise ValueError("Inconsistent grid summary")
    added = {}
    if dual:
        if (
            reference.summary() != report["summary"]["reference_check"]
            or len(reference.samples) != 2
        ):
            raise ValueError("Inconsistent reference summary")
        added = dict(
            reference_checks=dict(reference.samples),
            reference_summary=reference.summary(),
        )
    return dict(
        **added,
        primary_sha256=digest(points),
        inputs_sha256=row["input_sha256"],
        paths=row["paths"],
        checks=checks,
        summary=summary,
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--grid", type=Path, help="A new 1000-trial gust benchmark folder")
    cli.add_argument("--workers", type=int, default=2)
    args = cli.parse_args()
    print(
        json.dumps(
            grid_checks(args.grid) if args.grid else wind_checks(args.workers),
            indent=2,
            allow_nan=False,
        )
    )
