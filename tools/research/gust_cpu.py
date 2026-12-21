"""Nine ABBA blocks on the gust-enabled GUI. Only the benchmark wraps workers."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
from time import monotonic, process_time_ns, sleep
from unittest.mock import patch

import numpy as np

from rocket import grid_check
from rocket.dispersion import _run_trial
from rocket.kernel import _Flight
from tools.research.gust_timing import ORDER, WALL, read_export, summary
from tools.research.review21 import DATA, start, read, save
from tools.rules_dataset import digest

TRIALS = 1000
BLOCKS = 9
MODULE = "tools.research.gust_cpu"


def timed_trial(index, environment):
    """Runs inside the spawn worker. Count only attempts preceding acceptance."""
    solve = _Flight.solve
    check_flight = grid_check.product_flight
    work = Counter()

    def counted(self, target, phase, *args, **kwargs):
        before, retries = self.nfev, self.period_retries
        result = solve(self, target, phase, *args, **kwargs)
        used = int(self.nfev - before)
        lost = used - int(result[0].nfev)
        count = self.period_retries - retries
        if lost < 0 or bool(lost) != bool(count):
            raise ValueError("Inconsistent retry attribution")
        work["total"] += used
        work["discarded"] += lost
        work["retries"] += count
        work["total_" + phase] += used
        work["discarded_" + phase] += lost
        return result

    def audited(*args, **kwargs):
        # The trial reports only the primary solve. The CPU clock and evaluation
        # counts include both independent checks, including LSODA's retries.
        check = check_flight(*args, **kwargs)
        work["check_retries"] += check["period_retries"]
        return check

    with (
        patch.object(_Flight, "solve", counted),
        patch.object(grid_check, "product_flight", audited),
    ):
        begin = process_time_ns()
        row = _run_trial(index, environment)
        elapsed = process_time_ns() - begin
    if (
        row.get("error")
        or not work["total"]
        or work["retries"] != row["period_retries"] + work["check_retries"]
        or any(row[k]["status"] != "ok" for k in ("grid_check", "reference_check") if k in row)
    ):
        raise ValueError(("Invalid worker record", index, row.get("error")))
    row["work"] = dict(work)
    row["cpu_ns"] = elapsed
    row["worker_pid"] = os.getpid()
    return row


def batch(folder, engine, trials):
    from rocket import dispersion
    from tools.benchmark_dispersion import benchmark

    with patch.object(dispersion, "_run_trial", timed_trial):
        benchmark(trials, 4, folder, engine, hidden=True, gust=True)


def extract(path, engine, trials):
    row, points = read_export(path, engine, trials)
    if engine == "fixed" and trials == TRIALS:
        from tools.ci.v3_qualification import verify_grid
        from tools.research.product_controls import grid_checks

        verify_grid(grid_checks(path))
    data = json.loads((path / "report/result.json").read_bytes())["trials"]
    workers = Counter()
    work = Counter()
    for r in data:
        workers[str(r["worker_pid"])] += r["cpu_ns"]
        work.update(r["work"])
    if (
        not all(x > 0 for x in workers.values())
        or sum(r["period_retries"] for r in data) + work["check_retries"] != work["retries"]
    ):
        raise ValueError("Worker accounting mismatch")
    row.pop("longest_intervals", None)
    row.pop("ellipse", None)
    return dict(
        row,
        worker_ns=dict(workers),
        cpu_s=sum(workers.values()) / 1e9,
        nfev=dict(work),
        points_sha256=digest(points),
    )


def interval(values):
    x = np.asarray(values, dtype=float)
    if not len(x) or not np.isfinite(x).all() or min(x) <= 0:
        raise ValueError("Invalid measurements")
    boot = np.random.default_rng(20261207).choice(x, size=(10000, len(x)), replace=True)
    return dict(
        median=median(values),
        ci95=np.percentile(np.median(boot, axis=1), [2.5, 97.5]).tolist(),
    )


def analyze(rows):
    summary(rows, TRIALS, ORDER * BLOCKS)
    for r in rows:
        if (
            len(r["worker_ns"]) != 4
            or r["cpu_s"] != sum(r["worker_ns"].values()) / 1e9
            or not all(isinstance(ns, int) and ns > 0 for ns in r["worker_ns"].values())
            or not 0 <= r["nfev"]["discarded"] < r["nfev"]["total"]
            or any(
                sum(
                    value
                    for key, value in r["nfev"].items()
                    if key.startswith(field + "_")
                )
                != r["nfev"][field]
                for field in ("total", "discarded")
            )
            or r["load_peak"] < max(r["load_before"], r["load_after"])
        ):
            raise ValueError("Incomplete worker accounting")
    result = {}
    for engine in ("lsoda", "fixed"):
        runs = [r for r in rows if r["engine"] == engine]
        if len({r["points_sha256"] for r in runs}) != 1 or any(
            r["nfev"] != runs[0]["nfev"] for r in runs
        ):
            raise ValueError("Changed landing or accounting across repetitions")
        work = runs[0]["nfev"]
        result[engine] = dict(
            cpu_s=median(r["cpu_s"] for r in runs),
            wall_s=median(r[WALL] for r in runs),
            discarded_fraction=work["discarded"] / work["total"],
            nfev=work,
        )
    result["high_start"] = [
        i for i, r in enumerate(rows, 1) if r["load_before"] > r["cores"]
    ]
    result["high_end"] = [
        i for i, r in enumerate(rows, 1) if r["load_after"] > r["cores"]
    ]
    result["high_any"] = [
        i for i, r in enumerate(rows, 1) if r["load_peak"] > r["cores"]
    ]
    for key in ("cpu_s", WALL, "compute_elapsed_s"):
        values = []
        for i in range(0, len(rows), 4):
            a, b, c, d = [r[key] for r in rows[i : i + 4]]
            values.append((a + d) / (b + c))
        low = [
            v
            for ix, v in enumerate(values)
            if not set(range(ix * 4 + 1, ix * 4 + 5)).intersection(result["high_any"])
        ]
        result[key] = dict(
            groups=values,
            **interval(values),
            within_cores=interval(low) if low else None,
        )
    return result


def run(folder, output):
    meta = start()
    cores = os.cpu_count()
    folder.mkdir(exist_ok=True, parents=True)
    rows = []
    for i, engine in enumerate(ORDER * BLOCKS, 1):
        path = folder / f"{i:02d}-{engine}"
        record = path / "measurement.json"
        if record.exists():
            row = json.loads(record.read_bytes())
            fresh = extract(path, engine, TRIALS)
            if any(row[k] != v for k, v in fresh.items()):
                raise ValueError("Changed prior batch")
        else:
            while (load := os.getloadavg()[0]) > cores:
                print("waiting for idle", i, load, flush=True)
                sleep(15)
            cmd = [
                sys.executable,
                "-m",
                MODULE,
                "--batch",
                engine,
                "--folder",
                str(path),
            ]
            start_time = monotonic()
            peak = load
            with subprocess.Popen(cmd, stdout=subprocess.DEVNULL) as proc:
                while True:
                    try:
                        status = proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        peak = max(peak, os.getloadavg()[0])
                        if monotonic() - start_time > 660:
                            proc.kill()
                            raise TimeoutError("Incomplete GUI run") from None
                        continue
                    if status:
                        raise subprocess.CalledProcessError(status, cmd)
                    break
            after = os.getloadavg()[0]
            row = dict(
                extract(path, engine, TRIALS),
                load_before=load,
                load_after=after,
                load_peak=max(peak, after),
                cores=cores,
            )
            record.write_text(json.dumps(row, allow_nan=False))
        print(
            i,
            engine,
            row["cpu_s"],
            row[WALL],
            row["load_before"],
            row["load_after"],
            row["nfev"],
            flush=True,
        )
        rows.append(row)
    analyze(rows)
    save(output, meta, rows)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--folder", type=Path)
    cli.add_argument("--batch", choices=["lsoda", "fixed"])
    cli.add_argument("--trials", type=int, default=TRIALS)
    cli.add_argument("--output", type=Path, default=DATA / "cpu.json.gz")
    args = cli.parse_args()
    if args.batch:
        batch(args.folder, args.batch, args.trials)
    else:
        if args.folder:
            run(args.folder, args.output)
        print(json.dumps(analyze(read(args.output)), indent=2))
