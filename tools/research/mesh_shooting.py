"""Paired event-root ablation on project 100 and the preregistered low-margin cohort."""

import argparse
from contextlib import ExitStack
import hashlib
import json
import math
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.interpolate import CubicHermiteSpline

from rocket import fixed
from rocket.environment import flow_numbers
from rocket.kernel import _Flight
from rocket.motor import build_motor
from rocket.numerics import with_preset
from tools.ci.fixed_gust import PROTOCOL, ROOT, adaptive, metadata, project
from tools.rules_dataset import digest
from tools.verify_mesh import errors, settings, state_at

INDICES = range(304000, 304012)
POSITION_FLOOR_M = 1e-6


def historical_root(events, times, states, slopes, advance):
    """486a3b7 locator with the new call signature. Never used on the product path."""
    hits = []
    for number, event in enumerate(events):
        values = event.direction * event(times, states.T)
        crossings = np.flatnonzero((values[:-1] <= 0.0) & (values[1:] >= 0.0))
        if crossings.size:
            hits.append((int(crossings[0]), number))
    if not hits:
        return None
    index = min(hits)[0]
    span = slice(index, index + 2)
    segment = CubicHermiteSpline(times[span], states[span], slopes[span])
    roots = []
    for i, number in hits:
        if i != index:
            continue
        event = events[number]
        low, high = times[span]
        for _ in range(44):
            mid = (low + high) * 0.5
            if event.direction * event(mid, segment(mid)) >= 0.0:
                high = mid
            else:
                low = mid
        roots.append((float(high), number))
    time, number = min(roots)
    return index, number, time, segment(time), segment(time, 1)


def inputs(i):
    if i == 100:
        _, p, motor, env = settings(i)
        return p, motor, env, 0.1
    if i not in INDICES:
        raise ValueError("Unregistered project index")
    p = project(i)
    motor = build_motor(p)
    run = _Flight(p, motor, {}, None, None, None, False, False, False)
    target = (10 + 4 * (i - INDICES.start)) / 100
    shift = (run.diag.minimum_margin - target) * p["body"]["diameter_m"]
    return p, motor, {"cg_shift_m": shift}, target


def flight(i, p, motor, env, target, refine):
    if i == 100:
        q = p
        env = dict(env, fixed_mesh=bool(refine))
    else:
        q = with_preset(p, "fixed") if refine else adaptive(p)
        if refine and q["attitude"]["max_step_s"] != 0.02:
            raise ValueError("Incorrect fixed attitude step")
    run = _Flight(
        q,
        motor,
        dict(env, skip_risk=True, mesh_refine=refine or 1),
        None,
        None,
        None,
        False,
        False,
        False,
    )
    if not math.isclose(run.diag.minimum_margin, target, abs_tol=1e-12):
        raise ValueError("Static margin drift")
    status = run.advance(True)
    result = run.result(status, None)
    expected = "fixed-DOP853" if refine else "DOP853"
    if (result["status"], result["calc_path"], result["solver_id"]) != (
        "landed",
        "compiled",
        expected,
    ):
        raise ValueError(("Wrong solver or status", i, refine))
    data = {
        k: result[k]
        for k in (
            "status",
            "calc_path",
            "solver_id",
            "period_caps",
            "period_retries",
            "nfev",
            "state_dependent",
            "friction_nodes",
        )
    }
    data.update(
        refine=refine,
        solver_hash=digest(q),
        events=[e["event"] for e in result["events"]],
        times_s=[e["time_s"] for e in result["events"]],
    )
    return data, run


def position_check(values):
    if len(values) != 3 or not all(math.isfinite(x) and x >= 0 for x in values):
        raise ValueError("Expected three finite position errors")
    # A step finishing below the floor passes. A return above the floor must
    # still improve on the preceding level.
    failures = [
        j
        for j in (1, 2)
        if values[j] >= POSITION_FLOOR_M and values[j] >= values[j - 1]
    ]
    return dict(
        below_floor=any(v < POSITION_FLOOR_M for v in values),
        nondecreasing_levels=[2**j for j in failures],
    )


def compare(cases, exploratory=False):
    if any(x["events"] != cases[0][0]["events"] for x, _ in cases):
        raise ValueError("Changed event order")
    events = [dict(zip(x["events"], x["times_s"], strict=True)) for x, _ in cases]
    start = max(e["rail_exit"] for e in events)
    end = min(e["deployment"] for e in events)
    times = np.arange(start + 0.017, end, 0.037)
    states = [state_at(run, times) for _, run in cases]

    def delta(j, k):
        return errors(cases[j][0], cases[k][0], states[j], states[k])

    against = [delta(j, 3) for j in range(3)]
    check = position_check([e["position_m"] for e in against])
    coarse, fine = delta(0, 1), delta(1, 2)
    orders = {
        k: (math.log2(v / fine[k]) if min(v, fine[k]) > 1e-12 else None)
        for k, v in coarse.items()
        if k != "position_m" or exploratory or not check["below_floor"]
    }
    orders.setdefault("position_m", None)
    return dict(
        sample_count=len(times),
        first_s=times[0],
        last_s=times[-1],
        h_vs_half=coarse,
        half_vs_quarter=fine,
        against_adaptive=against,
        position_check=check,
        observed_order=orders,
        exploratory_legacy_order=exploratory,
        flights=[x for x, _ in cases],
    )


def study(i):
    p, motor, env, target = inputs(i)
    reference = flight(i, p, motor, env, target, 0)
    data = dict(
        index=i,
        project_hash=digest(p),
        body_hash=digest(p["body"]),
        env=env,
        target_margin_cal=target,
        gust=p["wind"]["gust_enabled"],
    )

    def experiment():
        cases = [flight(i, p, motor, env, target, r) for r in (1, 2, 4)]
        return compare([*cases, reference], exploratory=i == 100)

    if i != 100:
        return dict(**data, **experiment())

    solve = fixed.solve
    for name, shooting, friction in (
        ("hermite", False, False),
        ("shooting_only", True, False),
        ("shooting_and_friction", True, True),
        ("friction_only", False, True),
    ):
        nodes = []
        with ExitStack() as stack:
            if not shooting:
                stack.enter_context(patch.object(fixed, "first_root", historical_root))
            if not friction:
                stack.enter_context(
                    patch.object(fixed, "_friction_root", return_value=None)
                )
            stack.enter_context(patch.object(fixed, "solve", trace(solve, nodes, p)))
            result = experiment()
        data[name] = dict(**result, inserted_nodes=nodes)
    return data


def trace(solve, nodes, p):
    from rocket.environment import Environment

    atmosphere = Environment.from_project(p)

    def instrument(*args, **kwargs):
        sol = solve(*args, **kwargs)
        for t in sol.friction_nodes_s:
            y = sol.y[:, np.searchsorted(sol.t, t)]
            speed = args[0].point(t, y, True)["speed"]
            air = atmosphere.at(p["launch"]["altitude_m"] + y[2])
            mach, re = flow_numbers(air, speed, p["body"]["length_m"])
            nodes.append(
                dict(
                    refine=kwargs["refine"],
                    phase=args[6],
                    time_s=t,
                    mach=mach,
                    reynolds=re,
                )
            )
        return sol

    return instrument


def report(output):
    print("Frozen protocol", PROTOCOL, flush=True)
    info = metadata()
    files = [
        Path(__file__),
        Path("rocket/fixed.py"),
        Path("rocket/kernel.py"),
        Path("rocket/_friction.pxi"),
        Path("rocket/_point.pyx"),
        Path("rocket/_drag.pxi"),
    ]
    info["source_sha256"] = {
        path.name: hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        for path in files
    }
    output.mkdir(parents=True, exist_ok=True)

    def save(name, rows):
        content = dict(**info, rows=rows, rows_sha256=digest(rows))
        with (output / name).open("x", encoding="utf-8") as stream:
            json.dump(content, stream, allow_nan=False, indent=2)
            stream.write("\n")

    ablation = study(100)
    save("shooting_100.json", [ablation])
    for key, row in ablation.items():
        if isinstance(row, dict) and "observed_order" in row:
            print(
                key,
                row["observed_order"]["position_m"],
                row["inserted_nodes"],
                flush=True,
            )
    rows = []
    for i in INDICES:
        row = study(i)
        rows.append(row)
        print(
            i,
            [e["position_m"] for e in row["against_adaptive"]],
            row["position_check"],
            flush=True,
        )
    save("low_margin.json", rows)
    failed = [r["index"] for r in rows if r["position_check"]["nondecreasing_levels"]]
    print("Position counterexamples", failed)
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path, nargs="?", default=ROOT)
    report(cli.parse_args().output)
