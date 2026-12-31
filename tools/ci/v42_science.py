"""Recompute H3 and H4 from product code. Never use measured flights as gate fixtures."""

from copy import deepcopy
import cmath
from itertools import product
import json
import math
from pathlib import Path

import numpy as np
from scipy.integrate import solve_ivp

from rocket.flight import simulate
from rocket.environment import Environment
from rocket.flight_log import FORCES, REQUIRED, compare_flight_log
from rocket.motor import build_motor
from rocket.project import load_project
from rocket.rigid import RigidBody, basis

ROOT = Path(__file__).resolve().parents[2]
GATES = json.loads((ROOT / "validation/release/v42/gates.json").read_bytes())
DEMO = ROOT / "examples/飞控核对/六自由度单级.json"


def coupled():
    """For z=nx+i ny, I z''+(D-i K spin)z'+C z=0, K axial inertia."""
    p = load_project(DEMO)
    p["rigid_body"].update(roll_moment=0.0, roll_damping=0.0)
    body = RigidBody(p, {})
    i, k, c, d = 0.012, 0.0012, 0.6, 0.024
    angle = 1.0e-5
    rows = []
    for spin, sign in product((-25.0, 25.0), (-1, 1)):
        b = (d - 1j * k * spin) / i
        root = (-b + sign * cmath.sqrt(b * b - 4 * c / i)) / 2
        w = 1j * root * math.sin(angle)
        initial = (
            math.cos(angle / 2),
            0.0,
            math.sin(angle / 2),
            0.0,
            w.real / math.cos(angle),
            w.imag,
            spin,
        )

        def rhs(t, y):
            q, omega = y[:4], y[4:]
            axes = basis(q)
            x, u, _ = axes[2]
            return body.rates(
                q, omega, axes, (c * u, -c * x, 0.0), d, 1.0, 50.0, (i, i, k), False
            )[0]

        sol = solve_ivp(
            rhs,
            (0.0, 2.0),
            initial,
            method="DOP853",
            rtol=1.0e-11,
            atol=1.0e-14,
            t_eval=np.linspace(0, 2, 401),
        )
        if not sol.success:
            raise ValueError(sol.message)
        z = np.array([complex(*basis(q)[2][:2]) for q in sol.y[:4].T])
        frequency = float(np.polyfit(sol.t, np.unwrap(np.angle(z)), 1)[0])
        decay = float(-np.polyfit(sol.t, np.log(abs(z)), 1)[0])
        rows.append(
            dict(
                spin=spin,
                mode=sign,
                expected_rad_s=root.imag,
                observed_rad_s=frequency,
                expected_decay_s_inv=-root.real,
                observed_decay_s_inv=decay,
                frequency_pct=100 * abs(frequency / root.imag - 1),
                decay_pct=100 * abs(decay / root.real + 1),
            )
        )
    return rows


def fixture():
    p = load_project(DEMO)
    p["wind"].update(mode="constant", speed_m_s=0.0, gust_enabled=False)
    p["launch"].update(rail_tilt_deg=0.0, variable_gravity=False)
    p["solver"].update(
        output_step_s=1 / GATES["H4"]["sample_hz"], rtol=1.0e-9, atol=1.0e-11
    )
    return p


def synthetic(f, shift, noise, rng):
    rows = f["samples"]
    t = np.array([r["time_s"] for r in rows])
    x = (
        np.arange(
            -50, int((f["summary"]["apogee_time_s"] + 0.4) * GATES["H4"]["sample_hz"])
        )
        / GATES["H4"]["sample_hz"]
    )
    data = {k: np.interp(x, t, [r[k] for r in rows]) for k in REQUIRED}
    p = fixture()
    air = Environment.from_project(p)
    data["pressure_pa"] = np.array(
        [air.at(y + p["launch"]["altitude_m"]).pressure for y in data["altitude_m"]]
    )
    data["time_s"] = x + shift
    for k, key in [
        (FORCES[2], "axial_m_s2"),
        ("altitude_m", "height_m"),
        ("pressure_pa", "pressure_pa"),
    ]:
        data[k] += rng.normal(0, noise[key], len(x))
    return dict(data=data, observed={}, source_name="synthetic", source_sha256=None)


def injections():
    rules = GATES["H4"]
    p = fixture()
    nominal = simulate(p, build_motor(p))
    rng = np.random.default_rng(rules["seed"])
    rows = []
    for impulse, drag in product(rules["impulse_factors"], rules["drag_factors"]):
        q = deepcopy(p)
        for knot in q["motor"]["curve"]:
            knot[1] *= impulse
        q["body"]["drag_coefficient"] *= drag
        cda = (
            math.pi * (q["body"]["diameter_m"] / 2) ** 2 * q["body"]["drag_coefficient"]
        )
        f = simulate(q, build_motor(q))
        for shift, noise in product(rules["clock_s"], rules["noise_sigma"]):
            record = synthetic(f, shift, noise, rng)
            result = compare_flight_log(nominal, record, project=p)["diagnosis"]
            row = dict(
                impulse=impulse,
                drag=drag,
                shift_s=shift,
                noise=noise,
                diagnosis=result,
                true_cda_m2=cda,
                passed=False,
            )
            if result["status"] == "ok":
                gap = abs(result["equivalent_gap_pct"] - 100 * (1 - impulse))
                error = 100 * abs(result["measured_cda_m2"] / cda - 1)
                row.update(
                    gap_pp=gap,
                    cda_pct=error,
                    passed=gap <= rules["gap_pp"]
                    and error <= rules["cda_pct"]
                    and (
                        impulse != 1
                        or result["power_deficit"] == rules["false_positive"]
                    ),
                )
            rows.append(row)
    return rows


def report():
    h3, h4 = coupled(), injections()
    passed = (
        len(h3) == 4
        and all(r[k] <= v for r in h3 for k, v in GATES["H3"].items())
        and len(h4) == 48
        and all(r["passed"] for r in h4)
    )
    return dict(H3=h3, H4=h4, passed=passed)


if __name__ == "__main__":
    import sys

    data = report()
    with Path(sys.argv[1]).open("x", encoding="utf8") as f:
        json.dump(data, f, allow_nan=False, indent=2, ensure_ascii=False)
        f.write("\n")
    print("H3", data["H3"])
    print(
        "H4 failures",
        [
            (i, r.get("gap_pp"), r.get("cda_pct"), r["diagnosis"]["notes"])
            for i, r in enumerate(data["H4"])
            if not r["passed"]
        ],
    )
    raise SystemExit(not data["passed"])
