"""Paired end-to-end dispersion timings and deployment counts on native workers."""

import argparse
from collections import Counter
import math
import os
from pathlib import Path
from time import process_time_ns
from unittest.mock import patch

from rocket import dispersion
from rocket.dispersion import _run_trial
from rocket.project import default_project
from tools.ci.fixed_gust import metadata
from tools.public_flight_validation import fixture
from tools.rules_dataset import digest, write_json

ORDER = ("fast", "fixed", "fixed", "fast")


def timed_trial(index, environment):
    start = process_time_ns()
    row = _run_trial(index, environment)
    row["cpu_ns"] = process_time_ns() - start
    return row


def project(name):
    if name == "gust":
        p = default_project()
        p["wind"]["gust_enabled"] = True
        return p
    # Only pass the physical project to the built-in solver. The published
    # inertia and weather adapters are custom models, ineligible for this grid.
    return fixture(name)[0]


def batch(p, preset, trials, workers):
    config = dict(
        trials=trials,
        workers=workers,
        seed=20261207,
        auto_stop=False,
        numerical_preset=preset,
    )
    if p["wind"]["mode"] != "table":
        config["wind_speed_mean_m_s"] = 3.0
    with patch.object(dispersion, "_run_trial", timed_trial):
        result = dispersion.run_dispersion(p, config)
    return audit(p, preset, trials, workers, result)


def audit(p, preset, trials, workers, result):
    """Apply the same per-flight checks to a compute run or a GUI export."""
    rows = result["trials"]
    if result["cancelled"] or len(rows) != trials or result["workers"] != workers:
        raise ValueError("Incomplete batch")
    dual = p["recovery"]["main"]["enabled"]
    paths = Counter()
    fallbacks = []
    for i, row in enumerate(rows, 1):
        if (
            row["index"] != i
            or row["error"]
            or row["status"] != "landed"
            or row["calc_path"] != "compiled"
            or row["cpu_ns"] <= 0
            or row["deployment_altitude_m"] is None
            or (row["main_deployment_altitude_m"] is not None) != dual
        ):
            raise ValueError(
                ("Invalid flight or missing deployment", i, row.get("error"))
            )
        fallback = row["fixed_fallback"]
        expected = "LSODA" if preset == "fast" or fallback else "fixed-DOP853"
        if row["solver_id"] != expected or (fallback and preset != "fixed"):
            raise ValueError(("Unexpected solver", i))
        if fallback:
            fallbacks.append(i)
        paths[expected] += 1
    checks = {}
    if preset == "fixed":
        for key, n in (
            ("grid_check", math.ceil(trials / 100)),
            ("reference_check", trials // 500),
        ):
            audit = result["summary"][key]
            if (
                audit["sampled"] != n
                or audit["fallback_trials"] != len(fallbacks)
                or audit["compared"] + len(audit["fallback_indices"]) != n
            ):
                raise ValueError(("Incomplete audit", key))
            checks[key] = audit
    return dict(
        preset=preset,
        trials=trials,
        workers=workers,
        dual=dual,
        wall_s=result["elapsed_s"],
        cpu_s=sum(r["cpu_ns"] for r in rows) / 1e9,
        input_sha256=digest([r["inputs"] for r in rows]),
        landing_sha256=digest([[r["east_m"], r["north_m"]] for r in rows]),
        paths=paths,
        fallback_indices=fallbacks,
        checks=checks,
    )


def summarize(rows):
    if (
        tuple(r["preset"] for r in rows) != ORDER
        or len({(r["input_sha256"], r["trials"], r["workers"]) for r in rows}) != 1
    ):
        raise ValueError("Unpaired inputs")
    for a, b in ((rows[0], rows[3]), (rows[1], rows[2])):
        if any(a[k] != b[k] for k in ("landing_sha256", "fallback_indices", "checks")):
            raise ValueError("Non-repeatable run")

    def ratio(key):
        return (rows[0][key] + rows[3][key]) / (rows[1][key] + rows[2][key])

    return dict(
        cpu_speedup=ratio("cpu_s"),
        wall_speedup=ratio("wall_s"),
        unique_trials=rows[1]["trials"],
        fallbacks=len(rows[1]["fallback_indices"]),
    )


def run(output, names, trials, workers, fixed_only=False):
    machine = metadata()
    machine.pop("protocol")
    report = dict(machine=machine, cpus=os.cpu_count(), seed=20261207, batches={})
    for name in names:
        p = project(name)
        group = report["batches"][name] = dict(project_sha256=digest(p), runs=[])
        for preset in ("fixed",) if fixed_only else ORDER:
            row = batch(p, preset, trials, workers)
            group["runs"].append(row)
            print(
                name,
                preset,
                row["cpu_s"],
                row["wall_s"],
                row["paths"],
                [c["status"] for c in row["checks"].values()],
                flush=True,
            )
            write_json(output, report)
        if not fixed_only:
            group["comparison"] = summarize(group["runs"])
            print(name, group["comparison"], flush=True)
            write_json(output, report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--cases",
        nargs="+",
        choices=["gust", "ndrt", "bella"],
        default=["gust", "ndrt", "bella"],
    )
    parser.add_argument("--trials", type=int, default=500)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--fixed-only", action="store_true")
    args = parser.parse_args()
    run(args.output, args.cases, args.trials, args.workers, args.fixed_only)
