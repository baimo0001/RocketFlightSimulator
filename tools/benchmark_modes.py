"""Warm, single-process, same-scenario solver timings without GUI or profiling."""

import argparse
import json
from pathlib import Path
from statistics import median
from time import perf_counter

from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.numerics import with_preset
from rocket.project import default_project


def benchmark(repeats=7):
    for gust in (False, True):
        for drag in ("constant", "geometry"):
            for mode in ("reference", "fast", "fixed"):
                p = with_preset(default_project(), "reference" if mode == "fixed" else mode)
                p["body"]["drag_model"] = drag
                p["wind"].update(speed_m_s=5.0, gust_enabled=gust)
                motor = build_motor(p)
                times = []
                for i in range(repeats + 1):
                    start = perf_counter()
                    f = integrate_flight(
                        p, motor, dict(skip_risk=True, fixed_mesh=mode == "fixed"), retain_samples=False
                    )
                    elapsed = perf_counter() - start
                    if f["status"] != "landed":
                        raise RuntimeError(f["status"])
                    if i:
                        times.append(elapsed)
                print(mode, drag, gust, median(times), flush=True)
                yield dict(gust=gust, drag=drag, mode=mode, median_s=median(times), trials_s=times)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--repeats", type=int, default=7)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("Need at least one measurement")
    args.output.write_text(json.dumps(list(benchmark(args.repeats)), indent=2, allow_nan=False))
