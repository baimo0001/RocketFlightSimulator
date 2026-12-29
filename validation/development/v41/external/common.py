"""Geometry and mass inputs only. No flight solution is shared between programs."""

from pathlib import Path
from math import cos, hypot, radians, sin
import json

HERE = Path(__file__).resolve().parent
P = json.loads((HERE / "inputs.json").read_bytes())
OR_VARIANTS = {
    "single": ("matched", "half_step", "geometry", "drag", "inertia", "damping_off", "roll_off", "native"),
    "serial": ("matched", "half_step", "geometry", "inertia", "roll_off", "zero_weight", "native"),
}
RP_VARIANTS = ("matched", "half_step", "geometry", "roll_off", "motor_inertia")
RFS_VARIANTS = {
    "single": ("matched", "half_step", "damping_off", "roll_off"),
    "serial": ("matched", "half_step", "roll_off"),
}


def wind():
    w = -P["wind_speed_m_s"]
    theta = radians(P["wind_from_deg"])
    return w * sin(theta), w * cos(theta)


def pair_sum(a, b):
    """Combine coaxial (mass, x from nose, transverse I, axial I) tuples."""
    m, x, i, k = a
    n, y, j, axial = b
    mass = m + n
    return mass, (m * x + n * y) / mass, i + j + m * n / mass * (y - x) ** 2, k + axial


def shell(m, x, length, radius):
    return m, x, m * (length * length / 12 + radius * radius / 2), m * radius * radius


def airframe():
    parts = (shell(c["mass_kg"], c["position_m"], c["length_m"], c["radius_m"]) for c in P["parts"])
    total = next(parts)
    for part in parts:
        total = pair_sum(total, part)
    return total


def motor(fuel):
    return shell(
        P["motor_dry_kg"] + fuel,
        P["length_m"] - P["motor_length_m"] / 2,
        P["motor_length_m"],
        P["motor_diameter_m"] / 2,
    )


def lower(fuel):
    return shell(
        P["stage_structure_kg"] + P["stage_motor_dry_kg"] + fuel,
        P["length_m"] + P["stage_length_m"] / 2,
        P["stage_length_m"],
        P["diameter_m"] / 2,
    )


def initial(serial):
    total = pair_sum(airframe(), motor(P["propellant_kg"]))
    return pair_sum(total, lower(P["propellant_kg"])) if serial else total


def polar(serial):
    """Conical nose and trapezoidal fin set in the common low-Mach limit."""
    r, b, c, t, sweep = (P[k] for k in ("diameter_m", "fin_span_m", "fin_root_m", "fin_tip_m", "fin_sweep_m"))
    r /= 2
    width = hypot(2 * b, 2 * sweep + t - c)
    factor = (b + 2 * r) / (b + r)
    fins = factor * P["fin_count"] * (b / r) ** 2 / (1 + hypot(1, width / (c + t)))
    x = P["fin_position_m"] + (P["stage_length_m"] if serial else 0)
    x += (2 * sweep * (c + 2 * t) + c * c + c * t + t * t) / (6 * (c + t))
    return 2 + fins, (4 * P["nose_length_m"] / 3 + fins * x) / (2 + fins)


def motor_knots():
    """Densify the *same* linear thrust input. Give all programs common mass knots."""
    points = P["curve_s_n"]
    knots, impulse = [[0.0, 0.0, 0.0]], 0.0
    for (t0, f0), (t1, f1) in zip(points[:-1], points[1:], strict=True):
        steps = round((t1 - t0) / P["curve_interval_s"])
        for i in range(1, steps + 1):
            f = f0 + (f1 - f0) * i / steps
            t = round(t0 + (t1 - t0) * i / steps, 12)
            impulse += (f + knots[-1][1]) * (t - knots[-1][0]) * 0.5
            knots.append([t, f, impulse])
    for row in knots:
        row[2] = P["propellant_kg"] * (1 - row[2] / impulse)
    return knots


def write_properties(path):
    values = {k: v for k, v in P.items() if isinstance(v, (float, int))}
    values["wind_east"], values["wind_north"] = wind()
    values["air_mass"], values["air_cg"], values["air_i"], values["air_k"] = airframe()
    values["body_cna"], values["body_cp"] = polar(False)
    values["stack_cna"], values["stack_cp"] = polar(True)
    for k, col in zip(("time", "thrust", "fuel"), zip(*motor_knots(), strict=True), strict=True):
        values[k] = ",".join(map(str, col))
    path.write_text("".join(f"{k}={v}\n" for k, v in values.items()), encoding="ascii")
