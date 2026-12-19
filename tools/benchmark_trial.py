"""Uninstrumented wall time plus a separate instrumented B-mode run per cell."""

import argparse
import json
import os
import platform
from pathlib import Path
from statistics import median
from time import perf_counter
from unittest.mock import patch

from rocket import accelerator, kernel
from rocket.dynamics import FlightDynamics
from rocket.motor import build_motor
from rocket.project import default_project


def profile(run):
    evaluate, bind, solve = FlightDynamics.evaluate, accelerator.bind, kernel.solve_ivp
    cells = {kind: dict(calls=0, seconds=0.0) for kind in ("rhs", "diagnostic")}
    segments = []
    active = False
    native = False

    def timed(function):
        def wrapper(*args, **kwargs):
            cell = cells["rhs" if active else "diagnostic"]
            start = perf_counter()
            result = function(*args, **kwargs)
            cell["seconds"] += perf_counter() - start
            cell["calls"] += 1
            return result

        return wrapper

    def bind_probe(*args):
        nonlocal native
        point = bind(*args)
        native = point is not None
        return timed(point) if point else None

    def solve_probe(rhs, span, *args, **kwargs):
        nonlocal active
        active = True
        start = perf_counter()
        result = solve(rhs, span, *args, **kwargs)
        active = False
        segments.append(
            dict(
                start_s=span[0],
                end_s=float(result.t[-1]),
                nfev=result.nfev,
                solve_s=perf_counter() - start,
            )
        )
        return result

    with (
        patch.object(FlightDynamics, "evaluate", timed(evaluate)),
        patch.object(accelerator, "bind", bind_probe),
        patch.object(kernel, "solve_ivp", solve_probe),
    ):
        start = perf_counter()
        flight = run()
        elapsed = perf_counter() - start
    phases = {}
    for seg in segments:
        name = next(p["phase"] for p in reversed(flight["phases"]) if p["time_s"] <= seg["start_s"])
        phases[name] = phases.get(name, 0.0) + seg["solve_s"]
    return dict(
        native=native,
        profiled_s=elapsed,
        phases_s=phases,
        segments=segments,
        evaluate_fraction=sum(c["seconds"] for c in cells.values()) / elapsed,
        **cells,
    )


def benchmark(repeats, speed=5.0):
    for wind in ("constant", "power"):
        for drag in ("constant", "geometry"):
            for gust in (False, True):
                p = default_project()
                p["wind"].update(mode=wind, speed_m_s=speed, gust_enabled=gust)
                p["body"]["drag_model"] = drag
                motor = build_motor(p)

                def run(project=p, engine=motor):
                    return kernel.integrate_flight(
                        project, engine, {"skip_risk": True}, retain_samples=False
                    )

                row = dict(wind=wind, drag=drag, gust=gust)
                for mode in ("python", "candidate"):
                    with patch.dict(os.environ, NEBULA_PURE_PYTHON="1" if mode == "python" else "0"):
                        run()
                        durations = []
                        for _ in range(repeats):
                            start = perf_counter()
                            run()
                            durations.append(perf_counter() - start)
                        row[mode] = dict(median_s=median(durations), trials_s=durations, **profile(run))
                row["speedup"] = row["python"]["median_s"] / row["candidate"]["median_s"]
                print(
                    wind,
                    drag,
                    gust,
                    row["candidate"]["native"],
                    round(row["candidate"]["median_s"], 4),
                    round(row["speedup"], 2),
                    flush=True,
                )
                yield row


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--speed", type=float, default=5.0)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("repeats must be positive")
    data = dict(
        platform=platform.platform(),
        python=platform.python_version(),
        speed_m_s=args.speed,
        rows=list(benchmark(args.repeats, args.speed)),
    )
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(data, indent=2, allow_nan=False))
