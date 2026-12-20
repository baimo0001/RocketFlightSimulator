"""Post hoc deployment-state substitutions. All times in the archive are seconds."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import gzip
import json
from pathlib import Path
import numpy as np

from rocket.dynamics import FlightDynamics
from rocket.models import build_models
from rocket.motor import build_motor
from rocket.recovery23 import descent
from tools.research.or_controls import DATA, ex, review
from tools.v2_recovery_replay import FIELDS

LIMIT = 0.05
DEP = "RECOVERY_DEVICE_DEPLOYMENT"


def cases():
    path = DATA / "landing.json.gz"
    review("landing", path)
    raw = json.loads(gzip.decompress(path.read_bytes()))
    b = raw["data"]["0.001"]
    local, _ = ex.load(DATA / "external")
    rows = []
    for u, v, m, e in zip(
        local["local"], b["rows"], b["replay"], ex.inputs()[2], strict=True
    ):
        ex.check(u["id"] == v["id"] == m["id"] == e["id"], "Row mismatch")
        events = v["events"]
        delta = u["t_land"] - u["t_dep"] - (events["GROUND_HIT"] - events[DEP])
        group = (abs(delta) < LIMIT, "TUMBLE" in events)
        rows.append((group, u, v, m, e["project"], delta))
    return sorted(rows, key=lambda r: r[0])


def trial(job):
    (group, u, v, m, p, delta), tight = job
    s, events = v["state"], v["events"]
    motor, models = build_motor(p), build_models(p)
    a, b = np.asarray(u["entry"][1:]), np.array([s[k] for k in FIELDS])
    t0, t1 = u["entry"][0], s["time_s"]
    d0, d1 = u["t_dep"], events[DEP]
    duration = events["GROUND_HIT"] - d1
    ex.check(
        min(t0, t1) > motor.duration
        and not p["recovery"]["inflation_time_s"]
        and not p["recovery"]["main"]["enabled"],
        "Unexpected deployment",
    )
    end, step = p["solver"]["max_time_s"], p["wind"]["gust_step_s"]
    errors = {}
    # Extra post hoc run, outside the factorial design. Remove only the
    # apogee difference, retaining the actual drop to deployment.
    for mask in [*range(8 if tight else 16), 16]:
        t, dep = (t1, d1) if mask & 4 else (t0, d0)
        y = b.copy()
        y[:6] = a
        if mask == 16:
            y[2] -= u["apogee_m"] - v["reference"]["apogee_m"]
        if mask & 1:
            y[2] = b[2]
        if mask & 8:
            if mask & 2:
                y[3:5] = b[3:5]
            else:
                y[5] = b[5]
        elif mask & 2:
            y[3:6] = b[3:6]
        rhs = FlightDynamics(
            p, motor, {}, models, (0.0, 0.0, 1.0), {"primary": t}
        ).evaluate
        if tight:
            land = ex.adaptive_descent(rhs, t, end, y, step, 1e-12)[2]
        else:
            sol = descent(
                rhs,
                t,
                end,
                y,
                ["landing"],
                lambda: None,
                gust_step_s=step,
                max_step_s=p["solver"]["max_step_s"],
            )
            ex.check(len(sol.t_events[0]) == 1, "No landing")
            land = float(sol.t[-1])
        errors[str(mask)] = land - dep - duration
    target0 = u["dop853_tight"][2] - d0 - duration if tight else delta
    target7 = m["tight" if tight else "new"] - events["GROUND_HIT"]
    closure = max(abs(errors["0"] - target0), abs(errors["7"] - target7))
    ex.check(
        closure < 1e-8,
        f"{u['id']} endpoint mismatch {closure} {errors['0']} {target0} {errors['7']} {target7}",
    )
    return dict(
        id=u["id"],
        outside=not group[0],
        tumble=group[1],
        errors=errors,
        closure=closure,
        dz=float(a[2] - b[2]),
        dv=(a[3:6] - b[3:6]).tolist(),
        dt=d0 - d1,
        wait=(t0 - d0) - (t1 - d1),
        original=delta,
    )


def run():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tight", action="store_true")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    rows = [r for r in cases() if not args.tight or not r[0][0]]
    with ProcessPoolExecutor(args.workers) as pool:
        data = []
        for row in pool.map(trial, [(r, args.tight) for r in rows]):
            data.append(row)
            if len(data) % 10 == 1:
                print(len(data), row["id"], row["closure"], flush=True)
    args.output.write_bytes(
        gzip.compress(json.dumps(data, separators=(",", ":")).encode(), mtime=0)
    )


if __name__ == "__main__":
    run()
