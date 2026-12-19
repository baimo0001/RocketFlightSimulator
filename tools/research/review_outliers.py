"""Post-hoc reproductions of extreme diagnostic changes and threshold sensitivity."""

import argparse
import json
import math
import os
from pathlib import Path
from unittest.mock import patch

from scipy.optimize import brentq

from rocket import kernel, recovery23
from rocket.motor import build_motor
from rocket.numerics import with_preset
from rocket.project import default_project
from tools.v2_arch_probe import fixed_mesh
from tools.v2_invariants import fixture
from tools.verify_diagnostics import snapshot


def trace(i, preset):
    p = with_preset(fixture(i, "matrix"), preset)
    accept = kernel._Diagnostics.accept
    descent = recovery23.descent
    result = dict(index=i, preset=preset)

    def accepted(diag, t, sol, ts, ys, details, on_rail, rotational):
        if rotational:
            j = max(range(len(ts)), key=lambda n: details[n]["natural_frequency"])
            d = details[j]
            if d["natural_frequency"] > result.get("peak", {}).get("frequency_rad_s", -1.0):
                result["peak"] = dict(
                    t_s=float(ts[j]),
                    alpha_deg=math.degrees(d["alpha"]),
                    mach=d["mach"],
                    frequency_rad_s=d["natural_frequency"],
                    straddles_45=abs(d["alpha"] - math.pi / 4) < 1.0e-6,
                )
        return accept(diag, t, sol, ts, ys, details, on_rail, rotational)

    def instrument(rhs, start, end, y, names, cancel, **clock):
        result["entry"] = [start, *y[:6].tolist()]
        result["fine"] = fixed_mesh(rhs, start, end, y, 0.01)
        return descent(rhs, start, end, y, names, cancel, **clock)

    with (
        patch.object(kernel._Diagnostics, "accept", accepted),
        patch.object(recovery23, "descent", instrument),
    ):
        f = kernel.integrate_flight(p, build_motor(p), dict(skip_risk=True), retain_samples=False)
    s = f["summary"]
    result.update(
        status=f["status"],
        xy=[f["east_m"], f["north_m"]],
        max_alpha_deg=s["max_alpha_deg"],
        alpha_time_s=s["max_alpha_time_s"],
        retries=f["period_retries"],
        speed=s["landing_speed_m_s"],
        flags=f["assessment"]["launch_flags"],
    )
    return result


def example(i):
    a, b = (trace(i, preset) for preset in ("reference", "fast"))
    out = dict(reference=a, fast=b, distance_m=math.dist(a["xy"], b["xy"]))
    if "entry" in a:
        out.update(
            entry_dt_s=abs(a["entry"][0] - b["entry"][0]),
            entry_position_m=math.dist(a["entry"][1:4], b["entry"][1:4]),
            entry_velocity_m_s=math.dist(a["entry"][4:], b["entry"][4:]),
            fine_distance_m=math.dist(a["fine"][:2], b["fine"][:2]),
        )
    return out


def probe(metric, value, name):
    p = fixture(694, "matrix") if metric == "max_alpha_deg" else default_project()
    env = dict(skip_risk=True)
    if metric == "max_alpha_deg":
        p["wind"]["speed_m_s"] = value
    else:
        # Synthetic stress test only, stop shortly after the peak speed.
        p["solver"]["max_time_s"] = 1.52
        env["thrust_factor"] = value
    pure = name == "python"
    p = with_preset(p, "reference" if pure else name)
    with patch.dict(os.environ, NEBULA_PURE_PYTHON="1" if pure else "0"):
        return snapshot(kernel.integrate_flight(p, build_motor(p), env, retain_samples=False))


def threshold(metric, limit, lo, hi):
    # Deliberately select a point between two transition locations, not a prevalence sample.
    def crossing(preset):
        return brentq(
            lambda x: probe(metric, x, preset)["metrics"][metric] - limit, lo, hi, xtol=1.0e-11
        )

    left, right = crossing("reference"), crossing("fast")
    mid = 0.5 * (left + right)
    return dict(
        threshold=limit,
        reference_boundary=left,
        fast_boundary=right,
        input=mid,
        cases={name: probe(metric, mid, name) for name in ("reference", "fast", "python")},
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    data = dict(
        post_hoc=True,
        examples=[example(i) for i in (645, 473, 418)],
        thresholds={
            "max_alpha_deg": threshold("max_alpha_deg", 10.0, 4.36, 4.40),
            "max_mach": threshold("max_mach", 0.8, 3.0, 5.0),
        },
    )
    args.output.write_text(json.dumps(data, indent=2, allow_nan=False))
