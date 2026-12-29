"""Strict per-component Python/native parity. No residual floor or event matching by nearest time."""

import argparse
from copy import deepcopy
import json
import math
import os
from pathlib import Path
from unittest.mock import patch

import numpy as np

from rocket.flight import simulate
from rocket.kernel import _Flight
from rocket.motor import build_motor
from rocket.project import load_project, validate_project
from rocket.stages import Stack

SEED = 20261229
RELATIVE = 1.0e-12
ROOT = Path(__file__).resolve().parents[1]


def cases():
    pair = load_project(ROOT / "examples/山谷两级与六自由度.json")
    pair.pop("variants", None)
    plain = deepcopy(pair)
    plain.pop("boosters")
    plain.pop("terrain")
    constant = deepcopy(plain)
    constant["body"]["drag_model"] = "constant"
    constant["wind"].update(mode="constant", speed_m_s=0.0)
    constant["launch"].update(ground_pressure_pa=93000.0, variable_gravity=False)
    constant["rigid_body"].update(
        inertia_x_factor=1.11, inertia_y_factor=0.91, inertia_z_factor=1.25
    )
    constant["attitude"].update(
        thrust_tilt_east_deg=0.12,
        thrust_tilt_north_deg=-0.14,
        thrust_offset_east_m=0.0001,
        thrust_offset_north_m=-0.0001,
    )
    constant["recovery"]["main"].update(enabled=True)
    gust = deepcopy(plain)
    gust["wind"].update(mode="power", gust_enabled=True)
    triple = load_project(ROOT / "examples/三级飞行与脱离级余推.json")
    split = deepcopy(triple)
    split.pop("boosters")
    split.pop("terrain", None)
    return {
        "single": plain,
        "offset": constant,
        "gust": gust,
        "split": split,
        "two": pair,
        "five": triple,
    }


def vehicle(p, env):
    validate_project(p)
    engine = build_motor(p)
    if "boosters" in p:
        engine = Stack(p, engine)
    run = _Flight(p, engine, env, None, None, None, False, False, False)
    if run.fast is None:
        raise RuntimeError("Build the six-DOF extension and enable the native path")
    return run


def _error(actual, expected, where):
    if len(actual) != len(expected):
        raise AssertionError(f"{where}: changed shape")
    worst = 0.0
    for k, (a, b) in enumerate(zip(actual, expected, strict=True)):
        if not (math.isfinite(a) and math.isfinite(b)):
            raise AssertionError(f"{where}: nonfinite component {k}")
        if a == b:
            continue
        error = abs(a - b) / abs(b) if b else math.inf
        if error > RELATIVE:
            raise AssertionError(
                f"{where}: component {k} {a!r} vs {b!r}, relative {error:g}"
            )
        worst = max(worst, error)
    return worst


def _diagnostics(d):
    return [
        *d["axis"],
        *d["mass"],
        d["coefficients"].cp_m,
        d["coefficients"].axial,
        *(
            d[key]
            for key in ("speed", "alpha", "q", "mach", "cda", "natural_frequency")
        ),
        d["damping_ratio"] if d["damping_ratio"] is not None else -1.0,
    ]


def compare_states(count=10000):
    rng = np.random.default_rng(SEED)
    results = {}
    all_cases = cases()
    for j, (name, p) in enumerate(all_cases.items()):
        env = dict(
            mass_factor=1.03,
            cd_factor=0.943,
            cg_shift_m=0.001,
            thrust_factor=1.02,
            thrust_tilt_north_deg=-0.01,
            density_factor=1.03,
            mean_wind_ramp_m=0.6,
        )
        run = vehicle(p, env)
        deploy = run.motor.duration + 2.0
        run.deployments.update(primary=deploy, main=deploy + 0.8)
        clocks = [
            0.0,
            run.motor.duration,
            deploy,
            deploy + 0.8,
            *getattr(run.motor, "releases", ()),
        ]
        times = [
            x
            for t in clocks
            for x in (math.nextafter(t, -math.inf), t, math.nextafter(t, math.inf))
        ]
        n = count // len(all_cases) + int(j < count % len(all_cases))
        worst = diagnostics = 0.0
        for i in range(n):
            t = times[i] if i < len(times) else rng.uniform(0.0, deploy + 2.0)
            y = rng.standard_normal(13)
            y[:2] *= 30.0
            y[2] = rng.uniform(-2.0, 1400.0) if i % 5 else rng.uniform(10000.0, 19900.0)
            y[3:6] *= rng.uniform(0.00001, 320.0) if i % 13 else 0.0
            y[10:] *= 25.0
            where = (name, i, t)
            worst = max(
                worst, _error(run.fast(t, y), run.dynamics.evaluate(t, y), where)
            )
            a = run.fast(t, y, True)
            b = run.dynamics.evaluate(t, y, False, True)
            diagnostics = max(
                diagnostics, _error(_diagnostics(a), _diagnostics(b), where)
            )
        results[name] = dict(
            n=n, rhs_max_relative=worst, diagnostic_max_relative=diagnostics
        )
    return results


def compare_sections(each=2500):
    from rocket._rigid import SectionPoint
    from rocket.section_loads import SectionLoads

    rng = np.random.default_rng(SEED)
    run = vehicle(
        cases()["five"],
        dict(
            mass_factor=1.03,
            cd_factor=0.943,
            cg_shift_m=0.001,
            thrust_factor=1.02,
            thrust_tilt_north_deg=-0.01,
            density_factor=1.03,
            mean_wind_ramp_m=0.6,
        ),
    )
    results = {}
    for name, index in [
        ("booster", 0),
        ("booster", 1),
        ("upper", None),
        ("payload", None),
    ]:
        loads = SectionLoads(run, name, index)
        point = SectionPoint(loads).point
        start = run.motor.releases[index] if index is not None else 4.0
        end = loads.burnout or start
        key = name if index is None else f"booster_{index + 1}"
        worst = 0.0
        for i in range(each):
            t = float(
                rng.uniform(start, max(start, end) + (0.02 if i % 2 == 0 else 125.0))
            )
            y = rng.normal(size=13)
            y[:2] *= 22.0
            y[2] = rng.uniform(-3.0, 1500.0)
            y[3:6] *= 100.0
            y[10:13] *= 18.0
            cda = (
                0.0
                if name == "payload" or i % 3 == 0 or t < end
                else rng.uniform(0.001, 0.15)
            )
            worst = max(
                worst, _error(point(t, y, cda), loads.evaluate(t, y, cda), (key, i, t))
            )
        results[key] = dict(n=each, rhs_max_relative=float(worst))
    return results


def _tracks(f):
    return [f, *f.get("boosters", ()), *[f[k] for k in ("upper", "payload") if k in f]]


def compare_trajectories():
    results = {}
    for name, p in cases().items():
        with patch.dict(os.environ, NEBULA_PURE_PYTHON="1"):
            py = simulate(p, build_motor(p))
        native = simulate(p, build_motor(p))
        if (py["calc_path"], native["calc_path"]) != ("python", "compiled"):
            raise AssertionError("Backend selection failed")
        land = height = time = 0.0
        for a, b in zip(_tracks(native), _tracks(py), strict=True):
            if a["calc_path"] != "compiled" or b["calc_path"] != "python":
                raise AssertionError("Unexpected backend on an independent track")
            if not (a["status"] == b["status"] == "landed"):
                raise AssertionError((name, a["status"], b["status"]))
            land = max(
                land, math.hypot(a["east_m"] - b["east_m"], a["north_m"] - b["north_m"])
            )
            height = max(
                height,
                abs(a.get("summary", a)["apogee_m"] - b.get("summary", b)["apogee_m"]),
            )
            for x, y in zip(a["events"], b["events"], strict=True):
                if x["event"] != y["event"]:
                    raise AssertionError((name, x["event"], y["event"]))
                time = max(time, abs(x["time_s"] - y["time_s"]))
        if land > 1.0e-5 or height > 1.0e-5 or time > 1.0e-6:
            raise AssertionError((name, land, height, time))
        results[name] = dict(
            tracks=len(_tracks(native)),
            max_landing_m=land,
            max_apogee_m=height,
            max_event_s=time,
        )
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report = dict(
        seed=SEED,
        limit=RELATIVE,
        main=compare_states(),
        sections=compare_sections(),
        trajectories=compare_trajectories(),
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf8") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
        stream.write("\n")
    print(
        f"Passed {sum(r['n'] for k in ('main', 'sections') for r in report[k].values())} states and {len(report['trajectories'])} flights"
    )


if __name__ == "__main__":
    main()
