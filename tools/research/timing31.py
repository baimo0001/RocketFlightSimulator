"""Time nine complete GUI ABBA blocks on one native runner per project."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from time import sleep
from unittest.mock import patch

from rocket import __version__, dispersion
from rocket.grid_check import reference_selected, selected
from tools.benchmark_dispersion import benchmark
from tools.ci.continuous_grid import fingerprint
from tools.ci.fixed_gust import metadata
from tools.research import batch31
from tools.research.gust_cpu import BLOCKS, TRIALS, WALL, interval
from tools.rules_dataset import digest, write_json


def capture(folder, name, preset, trials):
    engine = "lsoda" if preset == "fast" else "fixed"
    with patch.object(dispersion, "_run_trial", batch31.timed_trial):
        benchmark(trials, 4, folder, engine, hidden=True, project=batch31.project(name))


def extract(folder, name, preset, trials=TRIALS):
    clock = json.loads((folder / "benchmark.json").read_bytes())
    raw = (folder / "report/result.json").read_bytes()
    result = json.loads(raw)
    project, cfg = result["project"], result["config"]
    row = batch31.audit(project, preset, trials, 4, result)
    if not (
        clock["version"] == result["version"] == __version__
        and cfg["numerical_preset"] == clock["preset"] == preset
        and cfg["seed"] == 20261207
        and not cfg["auto_stop"]
        and cfg["sampling"] == "random"
        and not cfg["compare_models"]
        and cfg["workers"] == clock["workers"] == 4
        and cfg["trials"] == clock["requested"] == clock["completed"] == trials
        and clock[WALL] >= clock["compute_elapsed_s"] == row["wall_s"] > 0
        and not row["fallback_indices"]
        and row["dual"] == (name == "ndrt")
        and project["wind"]["gust_enabled"] == (name == "gust")
        and project["wind"]["mode"] == ("power" if name == "gust" else "table")
        and project["attitude"]["mode"] == "B"
        and project["attitude"]["physics"] == "standard"
    ):
        raise ValueError("Wrong GUI configuration, timing or execution path")
    for key, choose in (
        ("grid_check", selected),
        ("reference_check", reference_selected),
    ):
        for r in result["trials"]:
            expected = preset == "fixed" and choose(cfg, r["index"])
            if (key in r) != expected or (expected and r[key]["status"] != "ok"):
                raise ValueError(("Bad sample", key, r["index"]))
    # Tk round-trips the wind table through its editor. Check the actual
    # exported physics for every batch, in addition to the sampled inputs.
    physical = {k: v for k, v in project.items() if k not in ("solver", "montecarlo")}
    return dict(
        row,
        export_s=clock[WALL],
        physical_sha256=digest(physical),
        valid=clock["valid"],
        report_sha256=hashlib.sha256(raw).hexdigest(),
    )


def analyze(rows):
    if (
        tuple(r["preset"] for r in rows) != batch31.ORDER * BLOCKS
        or len({(r["input_sha256"], r["physical_sha256"]) for r in rows}) != 1
    ):
        raise ValueError("Expected nine paired ABBA blocks")
    for r in rows:
        fixed = r["preset"] == "fixed"
        checks = {"grid_check": 10, "reference_check": 2} if fixed else {}
        if (
            r["trials"] != TRIALS
            or r["workers"] != 4
            or r["fallback_indices"]
            or r["paths"] != {("fixed-DOP853" if fixed else "LSODA"): TRIALS}
            or r["cpu_s"] <= 0
            or not r["export_s"] >= r["wall_s"] > 0
            or set(r["checks"]) != set(checks)
            or any(
                c["status"] != "ok"
                or c["sampled"] != checks[k]
                or c["compared"] != checks[k]
                for k, c in r["checks"].items()
            )
        ):
            raise ValueError("Incomplete measurement or audit")
    for preset in ("fast", "fixed"):
        if (
            len(
                {
                    (r["landing_sha256"], digest(r["checks"]), r["valid"])
                    for r in rows
                    if r["preset"] == preset
                }
            )
            != 1
        ):
            raise ValueError("Non-repeatable landings or audits")
    ratios = {k: [] for k in ("cpu_s", "export_s")}
    for i in range(0, len(rows), 4):
        a, b, c, d = rows[i : i + 4]
        for k in ratios:
            ratios[k].append((a[k] + d[k]) / (b[k] + c[k]))
    return {k: dict(groups=v, **interval(v)) for k, v in ratios.items()}


def load_average():
    # Windows does not expose the POSIX one-minute load average.
    return os.getloadavg()[0] if hasattr(os, "getloadavg") else None


def run(folder, name):
    folder.mkdir(parents=True, exist_ok=False)
    machine = metadata()
    machine.pop("protocol")
    data = dict(
        machine=machine,
        cores=os.cpu_count(),
        source=fingerprint(),
        version=__version__,
        case=name,
        seed=20261207,
        rows=[],
    )
    for i, preset in enumerate(batch31.ORDER * BLOCKS, 1):
        path = folder / f"{i:02d}-{preset}"
        while (load := load_average()) is not None and load > data["cores"]:
            sleep(15)
        subprocess.run(
            [
                sys.executable,
                "-m",
                "tools.research.timing31",
                str(path),
                name,
                "--single",
                preset,
            ],
            check=True,
            timeout=660,
            stdout=subprocess.DEVNULL,
        )
        row = dict(
            extract(path, name, preset), load_before=load, load_after=load_average()
        )
        print(i, name, preset, row["cpu_s"], row["export_s"], flush=True)
        data["rows"].append(row)
        write_json(folder / "summary.json", data)
    data["ratios"] = analyze(data["rows"])
    write_json(folder / "summary.json", data)
    print(json.dumps(data["ratios"], indent=2), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("case", choices=["gust", "ndrt"])
    parser.add_argument("--single", choices=["fast", "fixed"])
    args = parser.parse_args()
    if args.single:
        capture(args.folder, args.case, args.single, TRIALS)
    else:
        run(args.folder, args.case)
