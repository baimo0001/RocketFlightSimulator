"""Measure the time spent inside the h/2 and LSODA checks; do not infer a wall-time speedup."""

import argparse
import json
from pathlib import Path
from time import process_time_ns
from unittest.mock import patch

from rocket import dispersion, grid_check
from rocket.dispersion import _run_trial
from tools.research.product_controls import grid_checks


def timed_trial(index, environment):
    original = grid_check.check_trial
    elapsed = dict(refine_cpu_ns=0, reference_cpu_ns=0)

    def measured(*args, **kwargs):
        start = process_time_ns()
        result = original(*args, **kwargs)
        key = "reference_cpu_ns" if kwargs.get("reference") else "refine_cpu_ns"
        elapsed[key] = process_time_ns() - start
        return result

    with patch.object(grid_check, "check_trial", measured):
        start = process_time_ns()
        result = _run_trial(index, environment)
        total = process_time_ns() - start
    return dict(result, trial_cpu_ns=total, **elapsed)


def extra_cpu(folder):
    control = grid_checks(folder)
    rows = json.loads((folder / "report/result.json").read_bytes())["trials"]
    if any(
        not (0 <= r["refine_cpu_ns"] + r.get("reference_cpu_ns", 0) < r["trial_cpu_ns"])
        or bool(r.get("reference_cpu_ns")) != ("reference_check" in r)
        or bool(r["refine_cpu_ns"]) != ("grid_check" in r)
        for r in rows
    ):
        raise ValueError("Broken CPU measurements")
    total = sum(r["trial_cpu_ns"] for r in rows)
    extra = {r["index"]: r["refine_cpu_ns"] for r in rows if r["refine_cpu_ns"]}
    reference = {
        r["index"]: r["reference_cpu_ns"] for r in rows if r.get("reference_cpu_ns")
    }
    cost = sum(extra.values()) + sum(reference.values())
    return dict(
        primary_sha256=control["primary_sha256"],
        total_ns=total,
        check_ns=extra,
        reference_ns=reference,
        half_step_pct=100 * sum(extra.values()) / (total - cost),
        reference_pct=100 * sum(reference.values()) / (total - cost),
        relative_to_remaining_pct=100 * cost / (total - cost),
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--run", action="store_true")
    args = cli.parse_args()
    if args.run:
        from tools.benchmark_dispersion import benchmark

        args.folder.mkdir(parents=True, exist_ok=False)
        with patch.object(dispersion, "_run_trial", timed_trial):
            benchmark(1000, 4, args.folder, "fixed", hidden=True, gust=True)
    print(json.dumps(extra_cpu(args.folder), indent=2, allow_nan=False))
