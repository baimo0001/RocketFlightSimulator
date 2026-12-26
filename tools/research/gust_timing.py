"""Paired fast LSODA / fixed GUI timings on one shared, gust-enabled project."""

import argparse
from collections import Counter
import hashlib
import json
import math
import os
from pathlib import Path
from statistics import median
import subprocess
import sys

from rocket.project import COMMAND_DEFAULTS, SEPARATION_DEFAULTS
from tools.ci.fixed_gust import PROTOCOL, metadata
from tools.rules_dataset import digest

ORDER = ("lsoda", "fixed", "fixed", "lsoda")
PAIR = ("fixed", "lsoda")
WALL = "gui_wall_through_export_s"


def check_run(row, engine, trials):
    method = "LSODA" if engine == "lsoda" else "fixed-DOP853"
    preset = "fast" if engine == "lsoda" else "fixed"
    if not (
        row["engine"] == engine
        and row["preset"] == preset
        and row["paths"] == {"compiled/" + method: trials}
        and row["solver"]["method"] == method
        and row["solver"]["rtol"] == 1.0e-5
        and row["solver"]["atol"] == 1.0e-9
        and row["solver"]["max_step_s"] == 0.04
        and row["window"] == "1200x800"
        and row["wind"]["mode"] == "power"
        and row["wind"]["shear_exponent"] == 0.14
        and row["attitude_step_s"] == 0.02
        and row["requested"] == row["completed"] == row["valid"] == trials
        and row["workers"] == 4
        and row["seed"] == 20261207
        and row["sampling"] == "random"
        and not row["auto_stop"]
        and row["wind_speed_mean_m_s"] == 3.0
        and row["wind_speed_std_m_s"] == 1.0
        and row["wind"]["gust_enabled"]
        and row["wind"]["gust_fraction"] == 0.15
        and row["wind"]["gust_step_s"] == 0.1
        and row["wind"]["gust_tau_s"] == 2.0
        and row["positive_gust_count"] == trials
        and math.isfinite(row[WALL])
        and row[WALL] >= row["compute_elapsed_s"] > 0
    ):
        raise ValueError(("Wrong backend, inputs or incomplete run", engine))


def summary(rows, trials, schedule=ORDER):
    for row, name in zip(rows, schedule, strict=True):
        check_run(row, name, trials)
    if (
        len({r["input_sha256"] for r in rows}) != 1
        or len({r["physical_sha256"] for r in rows}) != 1
    ):
        raise ValueError("Changed weather or physical configuration")
    result = {}
    for engine in ("lsoda", "fixed"):
        runs = [r for r in rows if r["engine"] == engine]
        result[engine] = dict(
            wall_s=median(r[WALL] for r in runs),
            compute_s=median(r["compute_elapsed_s"] for r in runs),
        )
    for key in ("wall_s", "compute_s"):
        result["ratio_" + key] = result["lsoda"][key] / result["fixed"][key]
    return result


def physical_digest(project):
    """Match pre-3.2 exports only when all added recovery settings are defaults."""
    physical = {k: project[k] for k in ("body", "attitude", "motor", "recovery", "launch", "wind")}
    if project.get("separation", SEPARATION_DEFAULTS) != SEPARATION_DEFAULTS:
        physical["separation"] = project["separation"]
    physical["recovery"] = {
        key: value
        for key, value in project["recovery"].items()
        if key not in COMMAND_DEFAULTS or value != COMMAND_DEFAULTS[key]
    }
    return digest(physical)


def read_export(path, engine, trials):
    """Cross-check the clock record against the ordered trial export."""
    row = json.loads((path / "benchmark.json").read_bytes())
    raw = (path / "report/result.json").read_bytes()
    report = json.loads(raw)
    values = report["trials"]
    p = report["project"]
    cfg = report["config"]
    wind = p["wind"]
    payload = json.dumps([r["inputs"] for r in values], sort_keys=True, allow_nan=False)
    if (
        report["cancelled"]
        or report["elapsed_s"] != row["compute_elapsed_s"]
        or report["requested"] != trials
        or report["completed"] != trials
        or report["summary"]["counts"]["valid_landings"] != trials
        or report["workers"] != row["workers"]
        or sum(bool(r["period_caps"]) for r in values) != row["period_cap_flights"]
        or sum(bool(r["period_retries"]) for r in values) != row["period_retry_flights"]
        or len(values) != trials
        or cfg["numerical_preset"] != row["preset"]
        or cfg["trials"] != trials
        or any(
            cfg[k] != row[k]
            for k in (
                "seed",
                "workers",
                "auto_stop",
                "sampling",
                "wind_speed_mean_m_s",
                "wind_speed_std_m_s",
            )
        )
        or p["solver"] != row["solver"]
        or wind != row["wind"]
        or p["attitude"]["physics"] != "standard"
        or p["attitude"]["mode"] != "B"
        or p["attitude"]["max_step_s"] != row["attitude_step_s"]
        or hashlib.sha256(payload.encode()).hexdigest() != row["input_sha256"]
        or Counter(r["calc_path"] + "/" + r["solver_id"] for r in values)
        != row["paths"]
        or any(
            r["index"] != i
            or not r["valid"]
            or r["error"]
            or r["status"] != "landed"
            or r["fixed_fallback"]
            or r["state_dependent"] != (engine == "fixed")
            or not all(map(math.isfinite, [r["east_m"], r["north_m"]]))
            for i, r in enumerate(values, 1)
        )
    ):
        raise ValueError(("Inconsistent trial export", path))
    row["positive_gust_count"] = sum(
        r["inputs"].get(
            "gust_sigma_m_s",
            math.hypot(r["inputs"]["wind_east_m_s"], r["inputs"]["wind_north_m_s"])
            * wind["gust_fraction"],
        )
        > 0
        for r in values
    )
    row["physical_sha256"] = physical_digest(p)
    row["report_sha256"] = hashlib.sha256(raw).hexdigest()
    row["report_time"] = report["created_at"]
    check_run(row, engine, trials)
    return row, [(r["east_m"], r["north_m"]) for r in values]


def run(folder, trials, schedule=ORDER, *, collect=False):
    data = dict(
        **metadata(), post_hoc=True, rows=[], load_controlled=False, collected=collect
    )
    if collect:
        data["collector_commit"] = data.pop("commit")
    print("Frozen protocol", PROTOCOL, "run", data, flush=True)
    folder.mkdir(exist_ok=True, parents=True)
    previous = None
    for order, engine in enumerate(schedule):
        path = folder / f"{order + 1}-{engine}"
        load = None
        if not collect:
            load = os.getloadavg() if hasattr(os, "getloadavg") else None
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "tools.benchmark_dispersion",
                    "--gust",
                    "--hidden",
                    "--engine",
                    engine,
                    "--trials",
                    str(trials),
                    "--workers",
                    "4",
                    "--output",
                    str(path),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                timeout=650,
            )
        row, points = read_export(path, engine, trials)
        row["loadavg_before"] = load
        print(order + 1, engine, row[WALL], row["compute_elapsed_s"], flush=True)
        data["rows"].append(row)
        if order % 2:
            shifts = [
                1000 * math.dist(a, b) for a, b in zip(previous, points, strict=True)
            ]
            data.setdefault("paired_max_mm", []).append(max(shifts))
            if schedule == PAIR:
                data["paired_horizontal_mm"] = shifts
        previous = points
    data["summary"] = summary(data["rows"], trials, schedule)
    print(data["summary"], flush=True)
    out = folder / ("collected.json" if collect else "timings.json")
    out.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return data


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument("--trials", type=int, default=128)
    cli.add_argument(
        "--pair", action="store_true", help="One fixed / LSODA pair instead of ABBA"
    )
    cli.add_argument(
        "--collect",
        action="store_true",
        help="Audit completed exports in the output directory without re-running trials",
    )
    args = cli.parse_args()
    run(args.output, args.trials, PAIR if args.pair else ORDER, collect=args.collect)
