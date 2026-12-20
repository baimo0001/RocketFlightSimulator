"""Post hoc. Replay all five observed entries per cell with and without clock feedback."""

from itertools import combinations
import gzip
import json
import math

import numpy as np

from rocket.dynamics import FlightDynamics
from rocket.models import build_models
from rocket.motor import build_motor
from rocket.recovery23 import descent
from tools.ci.gust_clock import endpoint
from tools.research.gust_feedback import replay_clock
from tools.research.or_controls import DATA, ex, review
from tools.v2_recovery_replay import FIELDS


def diameter(points):
    return max(math.dist(a, b) for a, b in combinations(points, 2))


def cell(project, runs):
    records = [row for batch in runs for row in batch["rows"]]
    starts = {r["state"]["time_s"] for r in records}
    ex.check(len(starts) == 1 and len(records) == 5, "Incompatible entries")
    t = starts.pop()
    states = [[r["state"][name] for name in FIELDS] for r in records]
    motor = build_motor(project)
    ex.check(
        t > motor.duration
        and not project["recovery"]["inflation_time_s"]
        and not project["recovery"]["main"]["enabled"],
        "Expected unpowered, fully deployed descent",
    )
    clock = dict(
        gust_step_s=project["wind"]["gust_step_s"],
        max_step_s=project["solver"]["max_step_s"],
    )
    schedule, rows = [], []
    for i, initial in enumerate(states):
        y = np.array(initial)
        rhs = FlightDynamics(
            project, motor, {}, build_models(project), (0.0, 0.0, 1.0), {"primary": t}
        ).evaluate
        args = rhs, t, project["solver"]["max_time_s"], y, ["landing"], lambda: None
        old = endpoint(descent(*args, trace=schedule if i == 0 else None))
        fixed_times = replay_clock(rhs, y, schedule)
        if i == 0:
            ex.check(old == fixed_times, "Failed to reproduce the first entry")
        new = endpoint(descent(*args, **clock))
        rows.append(dict(old=old, fixed_times=fixed_times, new=new))
    return dict(
        entry_m=diameter([s[:3] for s in states]),
        entry_m_s=diameter([s[3:6] for s in states]),
        horizontal_m={k: diameter([r[k][:2] for r in rows]) for k in rows[0]},
        landing_s={k: diameter([[r[k][2]] for r in rows]) for k in rows[0]},
        endpoints=rows,
    )


def collect():
    path = DATA / "jvm.json.gz"
    review("jvm", path)
    data = json.loads(gzip.decompress(path.read_bytes()))
    projects = {e["id"]: e["project"] for e in ex.inputs()[2]}
    return dict(
        source=data["sha256"],
        cases={
            key: {k: cell(projects[key], runs) for k, runs in cells.items()}
            for key, cells in data["data"]["cases"].items()
        },
    )


if __name__ == "__main__":
    print(json.dumps(collect(), allow_nan=False, indent=2))
