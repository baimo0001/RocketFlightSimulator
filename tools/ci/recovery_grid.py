"""Exercise complete standard B flights across recovery stiffness and deployment seams."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from itertools import product
import json
import math
from pathlib import Path

from scipy.optimize import brentq

from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.numerics import with_preset
from rocket.project import default_project, validate_project

MASSES = (0.05, 0.078, 0.22, 1.0, 5.0)
SPEEDS = (5.0, 25.0, 75.0, 140.0, 230.0)
AREAS = (0.01, 0.12, 0.6, 0.96, 6.0, 60.0)
INFLATIONS = (0.0, 0.002, 0.02, 0.1, 0.5)
KINDS = ("single", "replace", "add")


def regression(area):
    p = default_project()
    p["recovery"].update(
        mode="motor_delay", delay_s=0.0, area_m2=area, inflation_time_s=0.0
    )
    p["motor"]["ejection_delay_s"] = 0.0
    if area == 0.5:
        for part in p["body"]["parts"]:
            part["mass_kg"] *= 0.35
        p["motor"].update(
            dry_mass_kg=0.015,
            propellant_mass_kg=0.008,
            curve=[[0.0, 0.0], [0.05, 14.0], [0.6, 11.0], [0.7, 0.0]],
        )
    return p


def reference(p, motor):
    # Set the independent control directly, so changes to the product preset cannot
    # silently relax the acceptance reference.
    q = dict(
        p,
        solver=dict(
            p["solver"], method="LSODA", rtol=1e-11, atol=1e-12, max_step_s=0.002
        ),
        attitude=dict(p["attitude"], max_step_s=0.002),
    )
    return integrate_flight(q, motor, retain_samples=False)


def synthetic(mass, amplitude):
    p = regression(0.8)
    for part in p["body"]["parts"]:
        part["mass_kg"] *= mass / 0.22
    p["motor"].update(
        dry_mass_kg=mass * 0.04 / 0.22,
        propellant_mass_kg=0.05 * mass,
        curve=[[0.0, 0.0], [0.005, amplitude], [0.095, amplitude], [0.1, 0.0]],
    )
    p["launch"]["rail_length_m"] = 0.05
    p["wind"].update(mode="constant", speed_m_s=0.5)
    return p


@lru_cache(maxsize=None)
def amplitude(mass, speed):
    def residual(value):
        p = synthetic(mass, value)
        p["solver"]["max_time_s"] = 0.101
        result = reference(p, build_motor(p))
        return (result["summary"]["deployment_airspeed_m_s"] or 0.0) - speed

    return brentq(residual, mass * 15, mass * (speed + 5) * 30, xtol=1e-7)


def case(mass, speed, cda, inflation, kind):
    p = synthetic(mass, amplitude(mass, speed))
    r = p["recovery"]
    r.update(area_m2=cda, drag_coefficient=1.0, inflation_time_s=inflation)
    if kind != "single":
        r["area_m2"] = cda * 0.1
        r["main_replace_drogue"] = kind == "replace"
        r["main"].update(
            enabled=True,
            mode="motor_delay",
            delay_s=0.01,
            area_m2=cda if kind == "replace" else 0.9 * cda,
            drag_coefficient=1.0,
            inflation_time_s=inflation,
        )
    return p


def compare(p):
    validate_project(p)
    motor = build_motor(p)
    b = reference(p, motor)
    a = integrate_flight(with_preset(p, "fixed"), motor, retain_samples=False)
    landed = a["status"] == b["status"] == "landed"
    fallback = a["fixed_fallback"]
    order = [e["event"] for e in a["events"]]
    match = order == [e["event"] for e in b["events"]]
    dt = (
        max(
            [
                abs(x["time_s"] - y["time_s"])
                for x, y in zip(a["events"], b["events"], strict=True)
            ]
            + [abs(a["summary"]["flight_time_s"] - b["summary"]["flight_time_s"])]
        )
        if match
        else None
    )
    dz = abs(a["summary"]["apogee_m"] - b["summary"]["apogee_m"])
    dr = (
        math.hypot(a["east_m"] - b["east_m"], a["north_m"] - b["north_m"])
        if landed
        else None
    )
    passed = (
        a["status"] == b["status"]
        and (landed or a["status"] == "truncated")
        and match
        and dt <= 0.001
        and dz < 0.001
        and (not landed or dr < 0.001)
        and a["calc_path"] == "compiled"
        and a["solver_id"] == ("LSODA" if fallback else "fixed-DOP853")
        and (
            not fallback
            or (
                a["events"] == b["events"]
                and a["summary"] == b["summary"]
                and any("回退 LSODA" in w for w in a["warnings"])
            )
        )
    )
    return dict(
        status=a["status"],
        expected=b["status"],
        order=order,
        fallback=fallback,
        speed=b["summary"]["deployment_airspeed_m_s"],
        apogee_mm=1000 * dz,
        horizontal_mm=1000 * dr if landed else None,
        event_ms=1000 * dt if match else None,
        passed=passed,
    )


def evaluate(item):
    i, (m, speed, cda, ramp) = item
    # Rotate the layouts for every dry mass, speed, area and inflation time.
    kind = KINDS[
        (
            MASSES.index(m)
            + SPEEDS.index(speed)
            + AREAS.index(cda)
            + INFLATIONS.index(ramp)
        )
        % 3
    ]
    meta = dict(
        index=i, mass_kg=m, target_speed=speed, cda=cda, inflation_s=ramp, layout=kind
    )
    try:
        values = compare(case(m, speed, cda, ramp, kind))
        if abs(values["speed"] - speed) > 0.001 or (
            "main_deployment" in values["order"]
        ) != (kind != "single"):
            values["passed"] = False
        return dict(meta, **values)
    except Exception as error:
        return dict(meta, passed=False, error=repr(error))


def main(output, workers):
    items = list(enumerate(product(MASSES, SPEEDS, AREAS, INFLATIONS)))
    output.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    with (
        ProcessPoolExecutor(workers) as pool,
        output.open("w", encoding="utf-8") as log,
    ):
        for row in pool.map(evaluate, items, chunksize=10):
            log.write(json.dumps(row, allow_nan=False) + "\n")
            rows.append(row)
            if len(rows) % 25 == 0:
                log.flush()
                print(len(rows), sum(not r["passed"] for r in rows), flush=True)
    failures = [r["index"] for r in rows if not r["passed"]]
    count = sum(bool(r.get("fallback")) for r in rows)
    print("Cases", len(rows), "fallback", count, "failed", len(failures), failures[:20])
    if len(rows) != 750 or not 0 < count < 750 or failures:
        raise SystemExit("Recovery validation failed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()
    main(args.output, args.workers)
