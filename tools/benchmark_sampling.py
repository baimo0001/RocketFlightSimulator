"""Compare 20 independent scrambles to the existing pseudorandom dispersion."""

import argparse
import json
import math
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from statistics import mean, stdev

from rocket import accelerator
from rocket.dispersion import sample_inputs
from rocket.dispersion_stats import ellipse_area
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.numerics import with_preset
from rocket.project import default_project


def initialize(backend):
    global project, motor, fixed
    if accelerator.Point is None:
        raise RuntimeError("Build the accelerator before running the full comparison")
    project = with_preset(default_project(), "fast")
    motor = build_motor(project)
    fixed = backend == "fixed"


def batch(draws):
    rows = []
    for env in draws:
        f = integrate_flight(
            project, motor, dict(env, skip_risk=True, fixed_mesh=fixed), retain_samples=False
        )
        expected = "fixed-DOP853" if fixed else "LSODA"
        if (f["calc_path"], f["solver_id"]) != ("compiled", expected):
            raise ValueError(("Unexpected worker backend", f["calc_path"], f["solver_id"]))
        rows.append(
            dict(
                east_m=f["east_m"],
                north_m=f["north_m"],
                status=f["status"],
                valid=f["assessment"]["model_valid"],
                **{k:f[k] for k in ("calc_path","solver_id","period_caps","period_retries")},
            )
        )
    return rows


def experiment(pool, sampling, n, seed):
    draws = sample_inputs(dict(trials=n, seed=seed, sampling=sampling, auto_stop=False))
    chunks = [draws[i : i + 32] for i in range(0, n, 32)]
    rows = [row for group in pool.map(batch, chunks) for row in group]
    area, valid = ellipse_area(rows)
    if valid != n or area is None or not math.isfinite(area) or area <= 0.0:
        raise ValueError("Incomplete or degenerate population")
    paths = {(r["calc_path"],r["solver_id"]) for r in rows}
    if len(paths)!=1:
        raise ValueError("Mixed solver paths")
    calc_path,solver_id=paths.pop()
    return dict(seed=seed, sampling=sampling, n=n, valid=valid, area_m2=area,
                calc_path=calc_path, solver_id=solver_id)


SCHEDULE = [
    (seed, method, n)
    for seed in range(2026121900, 2026121920)
    for method, n in [("sobol", 512), ("random", 2000)]
]


def checkpoint(path, backend, rows, **results):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(dict(backend=backend, rows=rows, **results), indent=2, allow_nan=False))
    temp.replace(path)


def resume(path, backend):
    data = json.loads(path.read_text())
    rows = data["rows"]
    keys = [(r["seed"], r["sampling"], r["n"]) for r in rows]
    if data["backend"] != backend or keys != SCHEDULE[: len(rows)]:
        raise ValueError("Expected the same solver and an unbroken prefix of paired batches")
    if any(r["n"] != r["valid"] or not math.isfinite(r["area_m2"]) or r["area_m2"] <= 0 for r in rows):
        raise ValueError("Invalid previous batch")
    return rows


def compare(rows):
    if len(rows) != 40 or any(r["n"] != r["valid"] for r in rows):
        raise ValueError("Require 40 complete batches")
    expected = set(SCHEDULE)
    if {(r["seed"], r["sampling"], r["n"]) for r in rows} != expected:
        raise ValueError("Incorrect seeds or sample sizes")
    ratios = {}
    for name in ("random", "sobol"):
        values = [r["area_m2"] for r in rows if r["sampling"] == name]
        if len(values) != 20:
            raise ValueError("Need all 20 independent seeds per method")
        ratios[name] = stdev(values) / mean(values)
    return dict(relative_sd=ratios, passed=ratios["sobol"] <= ratios["random"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--backend", choices=("lsoda", "fixed"), default="lsoda")
    parser.add_argument(
        "--resume", action="store_true", help="Continue the same build and configuration"
    )
    args = parser.parse_args()
    rows = resume(args.output, args.backend) if args.resume else []
    with ProcessPoolExecutor(args.workers, initializer=initialize, initargs=(args.backend,)) as pool:
        for seed, method, n in SCHEDULE[len(rows) :]:
            rows.append(experiment(pool, method, n, seed))
            checkpoint(args.output, args.backend, rows)
            print(rows[-1], flush=True)
    result = compare(rows)
    checkpoint(args.output, args.backend, rows, **result)
    print(result)
    if not result["passed"]:
        raise SystemExit(1)
