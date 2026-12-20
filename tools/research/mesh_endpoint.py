"""Retrospective event-by-event decomposition of large v1-to-v2 endpoint shifts."""

import argparse
from contextlib import ExitStack
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
import math
from pathlib import Path
from unittest.mock import patch

import numpy as np

from rocket import fixed
from rocket.kernel import _Flight
from rocket.motor import build_motor
from tools.ci.fixed_gust import PROTOCOL, ROOT, metadata
from tools.research.mesh_shooting import historical_root
from tools.rules_dataset import digest
from tools.verify_fixed import fixed_project


def run(p, selected, *, refine=1, friction=True):
    flight = _Flight(
        p,
        build_motor(p),
        dict(skip_risk=True, fixed_mesh=bool(refine), mesh_refine=refine or 1),
        None,
        None,
        None,
        False,
        False,
        False,
    )
    original = flight.integrate
    shooting = fixed.first_root
    roots = []

    def segment(rhs, target, phase, on_rail, functions, names, step, rtol, atol):
        def locate(events, times, states, slopes, advance):
            args = (events, times, states, slopes, advance)
            old = historical_root(*args)
            if old is None:
                return None
            i, number = old[:2]
            name = names[number]
            new = selected is None or name in selected
            answer = shooting(*args) if new else old
            roots.append(
                dict(
                    event=name,
                    shooting=new,
                    time_s=answer[2],
                    y=answer[3].tolist(),
                    left_s=times[i],
                    right_s=times[i + 1],
                    left_z_m=states[i, 2],
                    right_z_m=states[i + 1, 2],
                )
            )
            return answer

        with patch.object(fixed, "first_root", locate):
            return original(
                rhs, target, phase, on_rail, functions, names, step, rtol, atol
            )

    with ExitStack() as stack:
        if not friction:
            stack.enter_context(
                patch.object(fixed, "_friction_root", return_value=None)
            )
        stack.enter_context(patch.object(flight, "integrate", segment))
        status = flight.advance(False)
    f = flight.result(status, None)
    if (
        f["status"] != "landed"
        or f["calc_path"] != "compiled"
        or f["solver_id"] != ("fixed-DOP853" if refine else "DOP853")
    ):
        raise ValueError("Wrong status or solver")
    return dict(
        status=f["status"],
        calc_path=f["calc_path"],
        state_dependent=f["state_dependent"],
        xy=[f["east_m"], f["north_m"]],
        apogee_m=f["summary"]["apogee_m"],
        times_s=[e["time_s"] for e in f["events"]],
        order=[e["event"] for e in f["events"]],
        period_caps=f["period_caps"],
        period_retries=f["period_retries"],
        solver_id=f["solver_id"],
        friction_nodes=f["friction_nodes"],
        nfev=f["nfev"],
        roots=roots,
    )


def delta(a, b):
    if a["order"] != b["order"]:
        raise ValueError("Order changed")
    return dict(
        horizontal_mm=1000 * math.dist(a["xy"], b["xy"]),
        apogee_mm=1000 * (b["apogee_m"] - a["apogee_m"]),
        landing_ms=1000 * (b["times_s"][-1] - a["times_s"][-1]),
        event_ms=1000
        * max(abs(x - y) for x, y in zip(a["times_s"], b["times_s"], strict=True)),
    )


def diagnose(i, old, new, constant=False):
    p = fixed_project(i)
    if digest(p) != old["project_hash"] or digest(p) != new["project_hash"]:
        raise ValueError("Input drift")
    if constant:
        p["wind"]["mode"] = "constant"
    runs = {"adaptive": run(p, None, refine=0), "hermite": run(p, [], friction=False)}
    for name in ["clearance", "rail_exit", "apogee", "landing"]:
        if name == "rail_exit" and not p["launch"]["rail_length_m"]:
            continue
        runs[name + "_only"] = run(p, [name], friction=False)
    runs["except_landing"] = run(
        p, ["clearance", "rail_exit", "apogee"], friction=False
    )
    runs["shooting_only"] = run(p, None, friction=False)
    runs["v2"] = run(p, None)
    runs["v2_half"] = run(p, None, refine=2)
    runs["v2_quarter"] = run(p, None, refine=4)
    for key, row in runs.items():
        row["from_hermite"] = delta(runs["hermite"], row)
        row["from_adaptive"] = delta(runs["adaptive"], row)
        print(
            i,
            "constant" if constant else "power",
            key,
            *(
                round(x, 9)
                for x in [
                    row["from_hermite"]["horizontal_mm"],
                    row["from_adaptive"]["horizontal_mm"],
                    row["from_hermite"]["apogee_mm"],
                    row["from_hermite"]["landing_ms"],
                ]
            ),
            flush=True,
        )
    record = dict(
        index=i,
        project_hash=digest(p),
        drag=p["body"]["drag_model"],
        rail_length_m=p["launch"]["rail_length_m"],
        wind=p["wind"],
        runs=runs,
    )
    if not constant:
        record["hermite_vs_v1"] = delta(old, runs["hermite"])
        record["v2_vs_archive"] = delta(new, runs["v2"])
    return record


def reference(i):
    p = fixed_project(i)
    if (p["solver"]["method"], p["solver"]["rtol"], p["solver"]["atol"]) != (
        "DOP853",
        1e-10,
        1e-12,
    ):
        raise ValueError("Changed reference solver")
    return dict(
        index=i,
        project_hash=digest(p),
        body_hash=digest(p["body"]),
        **run(p, None, refine=0),
    )


def scores(rows, first, second):
    if len(rows) != 120 or len({r["body_hash"] for r in rows}) != 120:
        raise ValueError("Expected 120 distinct references")
    summary = {}
    for key, table in (("v1", first), ("v2", second)):
        pairs = []
        for i, (ref, candidate) in enumerate(zip(rows, table, strict=True)):
            if (
                ref["index"] != i
                or any(
                    ref[k] != candidate[k]
                    for k in (
                        "index",
                        "project_hash",
                        "body_hash",
                        "status",
                        "calc_path",
                    )
                )
                or ref["solver_id"] != "DOP853"
                or candidate["solver_id"] != "fixed-DOP853"
            ):
                raise ValueError(("Unexpected reference or candidate", i))
            pairs.append(delta(ref, candidate))
        summary[key] = {}
        for metric in ("horizontal_mm", "apogee_mm", "event_ms"):
            values = np.abs([d[metric] for d in pairs])
            if not np.isfinite(values).all():
                raise ValueError("Non-finite discrepancy")
            summary[key][metric] = dict(
                maximum=float(np.max(values)),
                worst=int(np.argmax(values)),
                p95=float(np.percentile(values, 95)),
            )
    return summary


def study(output, references=False):
    print("Frozen protocol", PROTOCOL, "post hoc", flush=True)
    data = metadata()
    data["post_hoc"] = True
    data["source_sha256"] = {
        path.name: hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        for path in [
            Path(__file__),
            Path("rocket/fixed.py"),
            Path("rocket/kernel.py"),
            Path("tools/research/mesh_shooting.py"),
        ]
    }
    a = json.loads((ROOT.parent / "fixed_arm64.json").read_text())["rows"]
    b = json.loads((ROOT / "arm64.json").read_text())["rows"]
    data["rows"] = []
    if references:
        with ProcessPoolExecutor(2) as pool:
            for row in pool.map(reference, range(120)):
                data["rows"].append(row)
                if len(data["rows"]) % 20 == 0:
                    print("Completed", len(data["rows"]), flush=True)
        data["summary"] = scores(data["rows"], a, b)
        print(data["summary"], flush=True)
    else:
        for i in [35, 98, 46]:
            for constant in (False, True):
                data["rows"].append(diagnose(i, a[i], b[i], constant))
    data["rows_sha256"] = digest(data["rows"])
    with output.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, allow_nan=False, separators=(",", ":"))
        stream.write("\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument("--references", action="store_true")
    args = cli.parse_args()
    study(args.output, args.references)
