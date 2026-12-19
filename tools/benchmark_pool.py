"""Measure cold start and task granularity without changing the production pool."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import json
import multiprocessing
from pathlib import Path
import pickle
from statistics import median
from time import perf_counter

from rocket.dispersion import _initialize_worker, _run_trial, project_config, sample_inputs
from rocket.motor import build_motor
from rocket.numerics import with_preset
from rocket.project import default_project


def benchmark(workers, trials, rounds):
    ctx = multiprocessing.get_context("spawn")
    p = with_preset(default_project(), "fast")
    p["montecarlo"] = project_config(p, dict(trials=trials, auto_stop=False, seed=20261207))
    inputs = sample_inputs(p["montecarlo"])
    motor = build_motor(p)
    control = None
    timings = {1: [], 32: [], 64: []}
    starts = []
    for turn in range(rounds):
        stop = ctx.Event()
        start = perf_counter()
        with ProcessPoolExecutor(
            max_workers=workers,
            mp_context=ctx,
            initializer=_initialize_worker,
            initargs=(p, motor, True, stop),
        ) as pool:
            order = list(timings)
            for size in [1, *order[turn % 3 :], *order[: turn % 3]]:
                results = list(pool.map(_run_trial, range(1, trials + 1), inputs, chunksize=size))
                elapsed = perf_counter() - start
                if control is None:
                    control = results
                    assert all(row["status"] == "landed" for row in control)
                assert results == control
                (starts if len(starts) == turn else timings[size]).append(elapsed)
                print(turn, size, elapsed, flush=True)
                start = perf_counter()
    return dict(
        workers=workers,
        trials=trials,
        rounds=rounds,
        rows_identical=True,
        pickle_bytes_per_row=len(pickle.dumps(control)) / trials,
        cold_s=starts,
        warm_s=timings,
        cold_median_s=median(starts),
        warm_median_s={str(k): median(v) for k, v in timings.items()},
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument("--workers", type=int, default=4)
    cli.add_argument("--trials", type=int, default=256)
    cli.add_argument("--rounds", type=int, default=3)
    args = cli.parse_args()
    data = benchmark(args.workers, args.trials, args.rounds)
    args.output.write_text(json.dumps(data, indent=2))
