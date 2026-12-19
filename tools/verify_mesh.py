"""Fixed B stress cases and separate state/event self-convergence checks."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import json
import math
from pathlib import Path

import numpy as np

from rocket.kernel import _Flight
from rocket.motor import build_motor
from rocket.project import validate_project
from tools.rules_dataset import digest
from tools.v2_invariants import fixture
from tools.verify_diagnostics import snapshot, compare

GROUPS = (
    "delay",
    "timed",
    "dual",
    "strong_wind",
    "tilt",
    "low_margin",
    "unstable",
    "compat",
)
# Selected before evaluating the fine-grid results. Include both smooth and gusty winds.
CONVERGENCE = (0, 21, 40, 63, 100)


def project(i):
    kind, j = GROUPS[i // 20], i % 20
    p = fixture(202000 + i, "matrix")
    p["solver"].update(max_time_s=180.0, method="DOP853", rtol=1e-10, atol=1e-12)
    p["attitude"]["physics"] = "openrocket23" if kind == "compat" else "standard"
    p["wind"]["gust_enabled"] = bool(j % 2)
    r = p["recovery"]
    r.update(mode="apogee", delay_s=0.5)
    if kind == "delay":
        r["delay_s"] = 0.8 + 0.1 * j
    elif kind == "timed":
        p["motor"]["ejection_delay_s"] = 4.0 + 0.2 * j
        r.update(mode="motor_delay", delay_s=0.0)
    elif kind == "dual":
        r.update(area_m2=0.035, main_replace_drogue=bool((j // 2) % 2))
        r["main"].update(enabled=True, mode="altitude", deploy_altitude_m=55.0 + j)
    elif kind == "strong_wind":
        p["wind"]["speed_m_s"] = 10.0 + 0.4 * j
    elif kind == "tilt":
        p["launch"]["rail_tilt_deg"] = 10.0 + 0.5 * j
    validate_project(p)
    return kind, p


def flight(p, motor, env, refine, dense=False):
    # Only this research harness opts a compatibility ascent into the fixed loop.
    # The production API continues to reject fixed_mesh for compatibility projects.
    run = _Flight(
        p,
        motor,
        dict(env, skip_risk=True, mesh_refine=refine or 1),
        None,
        None,
        None,
        False,
        False,
        False,
    )
    if not run.fast:
        raise ValueError("Require compiled built-in providers")
    run.fixed = bool(refine)
    status = run.advance(dense)
    result = snapshot(run.result(status, None))
    if not result["solver_id"].startswith("fixed-DOP853" if refine else "DOP853"):
        raise ValueError(result["solver_id"])
    return result, run


def settings(i):
    kind, p = project(i)
    m = build_motor(p)
    env = {}
    if kind in ("low_margin", "unstable"):
        d = _Flight(p, m, {}, None, None, None, False, False, False)
        target = (0.1 + 0.025 * (i % 20)) * (1 if kind == "low_margin" else -1)
        env["cg_shift_m"] = (d.diag.minimum_margin - target) * p["body"]["diameter_m"]
    return kind, p, m, env


def check(i):
    kind, p, m, env = settings(i)
    a, _ = flight(p, m, env, 0)
    b, _ = flight(p, m, env, 1)
    return dict(
        index=i,
        group=kind,
        project_hash=digest(p),
        env=env,
        gust=p["wind"]["gust_enabled"],
        reference=a,
        fixed=b,
    )


def state_at(run, times):
    states = np.full((12, len(times)), np.nan)
    for start, end, sol, _ in run.segments:
        mask = (times >= start) & (times <= end)
        if mask.any():
            states[:, mask] = sol(times[mask])
    if not np.isfinite(states).all():
        raise ValueError("Missing dense state")
    return states


def errors(a, b, sa, sb):
    diff = sa - sb
    result = {
        k: float(np.linalg.norm(diff[3 * j : 3 * j + 3], axis=0).max())
        for j, k in enumerate(("position_m", "velocity_m_s", "axis", "omega_rad_s"))
    }
    for name, t, u in zip(a["events"], a["times_s"], b["times_s"], strict=True):
        result[name + "_s"] = abs(t - u)
    return result


def convergence(i):
    kind, p, m, env = settings(i)
    cases = [flight(p, m, env, r, True) for r in (1, 2, 4, 0)]
    if any(x["events"] != cases[0][0]["events"] or x["status"] != "landed" for x, _ in cases):
        raise ValueError(("Event change", i))
    # Uniform absolute times in free flight. Do not mix in the deployment discontinuity.
    events = [dict(zip(a["events"], a["times_s"], strict=True)) for a, _ in cases]
    start, end = (
        max(e["rail_exit"] for e in events),
        min(e["deployment"] for e in events),
    )
    times = np.arange(start + 0.017, end, 0.037)
    states = [state_at(run, times) for a, run in cases]

    def delta(j, k):
        return errors(cases[j][0], cases[k][0], states[j], states[k])

    coarse, fine = delta(0, 1), delta(1, 2)
    orders = {
        k: math.log2(v / fine[k]) if min(v, fine[k]) > 1.0e-12 else None for k, v in coarse.items()
    }
    return dict(
        index=i,
        group=kind,
        gust=p["wind"]["gust_enabled"],
        sample_count=len(times),
        first_s=times[0],
        last_s=times[-1],
        h_vs_half=coarse,
        half_vs_quarter=fine,
        observed_order=orders,
        against_adaptive=[delta(j, 3) for j in range(3)],
        period_retries=[x["period_retries"] for x, _ in cases],
    )


def summary(rows):
    if len({r["project_hash"] for r in rows}) != 160:
        raise ValueError("Expected 160 distinct projects")
    groups = {key: [r for r in rows if r["group"] == key] for key in GROUPS}
    groups["standard"] = [r for r in rows if r["group"] != "compat"]
    result = {}
    for key, group in groups.items():
        stats = compare(group, "fixed")
        mm = {
            r["index"]: 1000 * math.dist(r["reference"]["xy"], r["fixed"]["xy"])
            for r in group
            if r["reference"]["xy"] and r["fixed"]["xy"]
        }
        result[key] = dict(
            n=stats["n"],
            landing_mm=stats["landing_mm"],
            over_1mm=[i for i, d in mm.items() if d >= 1.0],
            event_time_s=stats["event_time_s"],
            apogee_m=stats["diagnostics"]["apogee_m"],
            mismatch=stats["status_or_order_mismatch"],
            flag_flip_indices=stats["flag_flip_indices"],
            decision_flips=stats["decision_flips"],
            caps=sum(r["fixed"]["period_caps"] > 0 for r in group),
            retries=stats["period_retry_flights"],
            solvers=stats["solvers"],
        )
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument("--workers", type=int, default=4)
    args = cli.parse_args()
    with ProcessPoolExecutor(args.workers) as pool:
        rows = list(pool.map(check, range(160)))
        study = list(pool.map(convergence, CONVERGENCE))
    data = dict(groups=summary(rows), convergence=study)
    args.output.with_suffix(".summary.json").write_text(json.dumps(data, indent=2, allow_nan=False))
    args.output.write_text(json.dumps(dict(**data, rows=rows), allow_nan=False))
    for name, group in data["groups"].items():
        print(name, group["landing_mm"], group["mismatch"], group["retries"])
