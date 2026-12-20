"""Replay the original 120 projects and compare every fixed-grid result with arm64."""

import argparse
import json
import math
from pathlib import Path
import platform

from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from tools.rules_dataset import digest
from tools.verify_fixed import fixed_project

BASELINE = Path("validation/development/fixed_arm64.json")
LIVE_BASELINE = BASELINE.parent / "fixed_v2/arm64.json"
COUNT = 120


def generate(i):
    p = fixed_project(i)
    f = integrate_flight(
        p, build_motor(p), dict(skip_risk=True, fixed_mesh=True), retain_samples=False
    )
    if (f["solver_id"], f["calc_path"], f["status"]) != ("fixed-DOP853", "compiled", "landed"):
        raise ValueError(("Ineligible fixed flight", i))
    return dict(
        index=i,
        project_hash=digest(p),
        body_hash=digest(p["body"]),
        status=f["status"],
        order=[e["event"] for e in f["events"]],
        times_s=[e["time_s"] for e in f["events"]],
        apogee_m=f["summary"]["apogee_m"],
        xy=[f["east_m"], f["north_m"]],
        period_retries=f["period_retries"],
        period_caps=f["period_caps"],
        solver_id=f["solver_id"],
        calc_path=f["calc_path"],
    )


def compare(ref, rows):
    if len(ref) != COUNT or len(rows) != COUNT or len({r["body_hash"] for r in rows}) != COUNT:
        raise ValueError("Expected 120 distinct cases on both platforms")
    deltas = []
    for i, (a, b) in enumerate(zip(ref, rows, strict=True)):
        if a["index"] != i or any(
            a[k] != b[k]
            for k in (
                "index",
                "project_hash",
                "body_hash",
                "status",
                "order",
                "solver_id",
                "calc_path",
            )
        ):
            raise ValueError(("Changed fixture, path or events", i))
        if any(len(r["times_s"]) != len(r["order"]) or len(r["xy"]) != 2 for r in (a, b)):
            raise ValueError(("Missing event or endpoint", i))
        dt = [abs(x - y) * 1000 for x, y in zip(a["times_s"], b["times_s"], strict=True)]
        d = dict(
            horizontal_mm=1000 * math.dist(a["xy"], b["xy"]),
            apogee_mm=abs(a["apogee_m"] - b["apogee_m"]) * 1000,
            event_ms=max(dt),
        )
        if not all(map(math.isfinite, [*dt, *d.values()])):
            raise ValueError(("Non-finite comparison", i))
        deltas.append(d)
    return dict(
        maximum={k: max(d[k] for d in deltas) for k in deltas[0]},
        violations=[i for i, d in enumerate(deltas) if max(d.values()) > 1.0],
        retries=sum(bool(r["period_retries"]) for r in rows),
        retry_changes=[
            i
            for i, (a, b) in enumerate(zip(ref, rows, strict=True))
            if a["period_retries"] != b["period_retries"]
        ],
        deltas=deltas,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--freeze", action="store_true")
    from tools.ci.fixed_gust import PROTOCOL
    args = parser.parse_args()
    print("Frozen protocol", PROTOCOL, flush=True)
    data = dict(
        protocol=PROTOCOL,
        system=platform.system(),
        arch=platform.machine(),
        python=platform.python_version(),
        rows=list(map(generate, range(COUNT))),
    )
    if args.freeze:
        if (data["system"], data["arch"]) != ("Darwin", "arm64"):
            raise SystemExit("Only freeze the arm64 source on native Apple silicon")
        compare(data["rows"], data["rows"])
        with args.output.open("x") as out:
            json.dump(data, out, indent=2, allow_nan=False)
    else:
        frozen = json.loads(LIVE_BASELINE.read_text())
        if (frozen["system"], frozen["arch"]) != ("Darwin", "arm64"):
            raise ValueError("Wrong reference platform")
        diff = compare(frozen["rows"], data["rows"])
        args.output.write_text(json.dumps(dict(**data, comparison=diff), indent=2, allow_nan=False))
        print(data["arch"], {k: v for k, v in diff.items() if k != "deltas"})
        if diff["violations"]:
            raise SystemExit(1)
