"""Check the complete fixed-grid run and both frozen 23.09 time series for a candidate."""

import argparse
import json
from pathlib import Path
import subprocess

import numpy as np

from rocket import __version__
from tools.research import gust_external as ex
from tools.research.product_controls import grid_checks


def times(raw):
    _, original, entries, snapshot = ex.inputs()
    cases = ex.pairs(entries, original, snapshot, raw["external"])
    result = {}
    for (entry, _, refs), row in zip(cases, raw["local"], strict=True):
        wind = entry["project"]["wind"]["direction_deg"]
        errors = ex.errors(row, refs["frozen"], wind)
        result[row["id"]] = (
            errors["descent_abs_s"],
            abs(row["matched_delta_s"]["frozen"]),
        )
    if len(result) != 120 or not np.isfinite(list(result.values())).all():
        raise ValueError("Missing, duplicate or invalid 23.09 results")
    return result


def compare(base, trial):
    if base.keys() != trial.keys() or len(base) != 120:
        raise ValueError("Changed 23.09 cohort")
    report = {}
    for i, name in enumerate(("duration", "replay")):
        old = {key for key in base if base[key][i] >= 0.05}
        new = {key for key in trial if trial[key][i] >= 0.05}
        worse = {key for key in old if trial[key][i] > base[key][i]}
        before, after = [
            np.percentile([v[i] for v in data.values()], [95, 100])
            for data in (base, trial)
        ]
        report[name] = dict(
            outside=sorted(new),
            added=sorted(new - old),
            worse=sorted(worse),
            p95_s=float(after[0]),
            max_s=float(after[1]),
            original_pass=bool(after[0] <= 0.05 if i else after[1] < 0.05),
            no_regression=not (new - old or worse or bool(np.any(after > before))),
        )
    return report


def verify_grid(grid):
    archive = json.loads((ex.DATA.parent / "v3/grid.json").read_bytes())
    for key in ("primary_sha256", "inputs_sha256", "paths"):
        if grid[key] != archive[key]:
            raise ValueError(f"Changed primary series: {key}")
    for prefix, n in (("", 10), ("reference_", 2)):
        summary = grid[prefix + "summary"]
        if not (
            summary["fixed_trials"] == 1000
            and summary["sampled"] == summary["compared"] == n
            and summary["status"] == "ok"
            and summary["fallback_trials"] == 0
            and not summary["warning_indices"]
            and not summary["incomplete_indices"]
            and set(map(str, grid[prefix + "checks"])) == set(archive[prefix + "checks"])
            and summary["max_horizontal_mm"] < 1
            and summary["max_apogee_mm"] <= 1
            and summary["max_event_ms"] <= 1
        ):
            raise ValueError(f"Broken audit: {summary}")


def qualify(folder):
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    grid = grid_checks(folder / "grid")
    verify_grid(grid)
    baseline, _ = ex.load(ex.DATA)
    raw, report = ex.load(folder / "external")
    if (
        raw["source_commit"] != commit
        or not raw["clean_rocket_tree"]
        or raw["source_sha256"] != ex.sources()
    ):
        raise ValueError("Recompute with this clean source revision")
    comparison = compare(times(baseline), times(raw))
    frozen = report["comparisons"]["frozen"]
    checks = frozen["current"]["checks"]
    spatial_pass = all(
        checks[k]
        for k in ("vector_p95_pct", "vector_max_pct", "apogee_p95_pct", "along")
    )
    limited = spatial_pass and all(x["no_regression"] for x in comparison.values())
    return dict(
        commit=commit,
        version=__version__,
        grid=grid,
        openrocket=frozen,
        times=comparison,
        limited_scope_pass=limited,
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    args = cli.parse_args()
    result = qualify(args.folder)
    body = json.dumps(result, indent=2, allow_nan=False)
    (args.folder / "qualification.json").write_text(body, encoding="utf-8")
    print(body, flush=True)
    if not result["limited_scope_pass"]:
        raise SystemExit(
            "New 23.09 regression. Keep the failed candidate and its evidence."
        )
