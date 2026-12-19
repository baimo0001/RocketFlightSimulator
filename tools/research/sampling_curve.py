"""Independent replicate RSD curves, using nested prefixes within each replicate."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import json
import math
import multiprocessing
from pathlib import Path
import platform

import numpy as np
from rocket.dispersion import sample_inputs
from rocket.dispersion_stats import _ellipse, prediction_ellipse, ellipse_area
from tools.benchmark_sampling import initialize, batch

FIRST = 2026121900
REPLICATES = 100
SIZES = (128, 256, 512, 1024, 2048)
METHODS = ("random", "sobol")
METRICS = ("mean_distance_m", "mean_north_m", "cov_det_m4", "full_m2", "split_m2")
PATH = ("compiled", "fixed-DOP853")


def metrics(rows):
    xy = np.array([[r["east_m"], r["north_m"]] for r in rows])
    if (
        not all(r["status"] == "landed" and r["valid"] for r in rows)
        or not np.isfinite(xy).all()
    ):
        raise ValueError("Incomplete population, do not filter points out of a net")
    full = _ellipse(xy)
    split = prediction_ellipse(xy, method="split")
    if split["method"] != "split" or full["rank"] != 2:
        raise ValueError("Degenerate sample")

    def area(e):
        return math.pi * e["semi_major_m"] * e["semi_minor_m"]

    if area(split) != ellipse_area(rows)[0]:
        raise ValueError("Disagreement with production split ellipse")
    return dict(
        n=len(rows),
        mean_distance_m=float(np.linalg.norm(xy, axis=1).mean()),
        mean_north_m=float(xy[:, 1].mean()),
        mean_east_m=float(xy[:, 0].mean()),
        cov_det_m4=float(np.linalg.det(np.cov(xy.T, ddof=1))),
        full_m2=area(full),
        split_m2=area(split),
        fit_n=split["fit_n"],
    )


def experiment(pool, method, seed):
    draws = sample_inputs(
        dict(sampling=method, seed=seed, trials=SIZES[-1], auto_stop=False)
    )
    if any(x.get("gust_sigma_m_s", 0.0) for x in draws):
        raise ValueError("Unexpected gust")
    results = [
        item
        for chunk in pool.map(
            batch, [draws[i : i + 32] for i in range(0, len(draws), 32)]
        )
        for item in chunk
    ]
    paths = {(r["calc_path"], r["solver_id"]) for r in results}
    if len(results) != SIZES[-1] or paths != {PATH}:
        raise ValueError(("Incomplete run or wrong solver", len(results), paths))
    sizes = SIZES if method == "sobol" else (*SIZES, 2000)
    return dict(
        seed=seed,
        method=method,
        path=list(PATH),
        n=len(results),
        caps=sum(r["period_caps"] > 0 for r in results),
        retries=sum(r["period_retries"] > 0 for r in results),
        prefixes=[metrics(results[:n]) for n in sizes],
    )


def rsd(x):
    return x.std(axis=-1, ddof=1) / np.abs(x.mean(axis=-1))


def uncertainty(x, y):
    # Independent methods. Resample complete replicate estimates, never points within a net.
    rng = np.random.default_rng(2026122001)
    ratios = rsd(rng.choice(x, (10000, len(x)))) / rsd(rng.choice(y, (10000, len(y))))
    return dict(
        ratio=float(rsd(x) / rsd(y)),
        bootstrap95=np.quantile(ratios, [0.025, 0.975]).tolist(),
    )


def summarize(rows, first=FIRST):
    ix = {(r["method"], r["seed"]): r for r in rows}
    seeds = range(first, FIRST + REPLICATES)
    if len(ix) != len(rows) or set(ix) != {(m, s) for m in METHODS for s in seeds}:
        raise ValueError("Missing, duplicated or unexpected replicate")
    for row in rows:
        expected = SIZES if row["method"] == "sobol" else (*SIZES, 2000)
        if (
            tuple(row["path"]) != PATH
            or row["n"] != 2048
            or tuple(r["n"] for r in row["prefixes"]) != expected
        ):
            raise ValueError("Unexpected path or prefix")

    def values(m, n, key):
        v = np.array(
            [next(r[key] for r in ix[m, s]["prefixes"] if r["n"] == n) for s in seeds]
        )
        if not np.isfinite(v).all():
            raise ValueError("Non-finite metric")
        return v

    curves = []
    for method in METHODS:
        for n in SIZES if method == "sobol" else (*SIZES, 2000):
            stats = {}
            for key in METRICS:
                x = values(method, n, key)
                stats[key] = dict(
                    mean=float(x.mean()),
                    rsd=float(rsd(x)),
                    replicate_se=float(x.std(ddof=1) / math.sqrt(len(x))),
                )
            curves.append(
                dict(
                    method=method,
                    n=n,
                    metrics=stats,
                    sd_mean_east_m=float(values(method, n, "mean_east_m").std(ddof=1)),
                )
            )
    contrasts = {}
    for n in (*SIZES, 2000):
        a = 512 if n == 2000 else n
        contrasts[f"sobol_{a}_vs_random_{n}"] = {
            k: uncertainty(values("sobol", a, k), values("random", n, k))
            for k in METRICS
        }
    return dict(
        first=first,
        seeds=len(seeds),
        calc_path=PATH[0],
        solver_id=PATH[1],
        curves=curves,
        comparisons=contrasts,
        flights=sum(r["n"] for r in rows),
        period_retry_flights=sum(r["retries"] for r in rows),
        period_cap_flights=sum(r["caps"] for r in rows),
    )


def collect(rows, output):
    rows.sort(key=lambda r: (r["seed"], r["method"]))
    data = summarize(rows)
    data["new_80_split"] = summarize(
        [r for r in rows if r["seed"] >= FIRST + 20], FIRST + 20
    )["comparisons"]["sobol_512_vs_random_2000"]["split_m2"]
    output.write_text(json.dumps(dict(summary=data, rows=rows), allow_nan=False))
    output.with_suffix(".summary.json").write_text(
        json.dumps(data, indent=2, allow_nan=False)
    )
    print("RSD_REPORT", json.dumps(data, allow_nan=False))
    for r in rows:
        print("SEED_REPORT", json.dumps(r, allow_nan=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--shard", type=int, choices=range(10))
    parser.add_argument("--merge", type=Path)
    args = parser.parse_args()
    if args.merge:
        rows = [
            r
            for i in range(10)
            for r in json.loads((args.merge / f"shard-{i}.json").read_text())
        ]
        collect(rows, args.output)
    else:
        selected = (
            range(REPLICATES)
            if args.shard is None
            else range(args.shard, REPLICATES, 10)
        )
        rows = []
        print(platform.system(), platform.machine(), platform.python_version())
        with ProcessPoolExecutor(
            args.workers,
            mp_context=multiprocessing.get_context("spawn"),
            initializer=initialize,
            initargs=("fixed",),
        ) as pool:
            for offset in selected:
                for method in METHODS:
                    row = experiment(pool, method, FIRST + offset)
                    rows.append(row)
                    print(
                        row["method"],
                        row["seed"],
                        row["prefixes"][-1]["split_m2"],
                        flush=True,
                    )
                    args.output.write_text(json.dumps(rows, allow_nan=False))
        if args.shard is None:
            collect(rows, args.output)
