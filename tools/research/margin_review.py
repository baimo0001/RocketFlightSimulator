"""Repeat the registered low-margin checks and retain accepted friction nodes."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np

from rocket.kernel import _Flight
from tools.ci.fixed_gust import ROOT, PROTOCOL
from tools.research.mesh_shooting import flight, inputs
from tools.research.review21 import DATA, read, save, start
from tools.rules_dataset import digest
from tools.verify_mesh import state_at

LEVELS = (1, 2, 4, 8)
REFS = (("DOP853", 1e-10), ("DOP853", 1e-12), ("RK45", 1e-12))


def check(case, constant=False):
    i = case["index"]
    p, m, env, target = inputs(i)
    if digest(p) != case["project_hash"] or env != case["env"]:
        raise ValueError("Changed low-margin input")
    if constant:
        p = dict(p, wind=dict(p["wind"], mode="constant"))
    times = np.arange(case["first_s"], case["last_s"] + 0.001, 0.037)
    if len(times) != case["sample_count"]:
        raise ValueError("Changed sample grid")
    mesh = []
    states = []
    solve = _Flight.solve
    for refine in LEVELS:
        nodes = []

        def record(self, *args, trace=nodes, **kwargs):
            result = solve(self, *args, **kwargs)
            trace.extend(float(t) for t in result[0].friction_nodes_s)
            return result

        with patch.object(_Flight, "solve", record):
            info, run = flight(i, p, m, env, target, refine)
        if len(nodes) != info["friction_nodes"]:
            raise ValueError("Unexpected friction count")
        mesh.append(
            dict(refine=refine, nodes=nodes, events=info["events"], nfev=info["nfev"])
        )
        states.append(state_at(run, times)[:3])
    refs = []
    ref_states = []
    for method, rtol in REFS:
        q = dict(
            p, solver=dict(p["solver"], method=method, rtol=rtol, atol=rtol * 0.01)
        )
        run = _Flight(
            q, m, dict(env, skip_risk=True), None, None, None, False, False, False
        )
        f = run.result(run.advance(True), None)
        if (f["status"], f["solver_id"], f["calc_path"]) != (
            "landed",
            method,
            "compiled",
        ):
            raise ValueError("Wrong reference")
        ref = state_at(run, times)[:3]
        ref_states.append(ref)
        diffs = [np.linalg.norm(x - ref, axis=0) for x in states]
        refs.append(
            dict(
                method=method,
                rtol=rtol,
                atol=rtol * 0.01,
                nfev=f["nfev"],
                errors_nm=[float(x.max() * 1e9) for x in diffs],
                peak_s=[float(times[x.argmax()]) for x in diffs],
                first_nm=[float(x[0] * 1e9) for x in diffs],
                primary_change_nm=float(
                    np.linalg.norm(ref - ref_states[0], axis=0).max() * 1e9
                ),
            )
        )
    return dict(
        index=i,
        project=digest(p),
        mode=p["wind"]["mode"],
        mesh=mesh,
        refs=refs,
        tight_difference_nm=float(
            np.linalg.norm(ref_states[1] - ref_states[2], axis=0).max() * 1e9
        ),
    )


def collect(path):
    meta = start()
    raw = json.loads((ROOT / "low_margin.json").read_bytes())
    if raw["protocol"] != PROTOCOL or digest(raw["rows"]) != raw["rows_sha256"]:
        raise ValueError("Changed cohort")
    cases = {r["index"]: r for r in raw["rows"]}
    rows = []
    for i, constant in ((304003, False), (304007, False), (304007, True)):
        row = check(cases[i], constant)
        print(row, flush=True)
        rows.append(row)
    save(path, meta, rows)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, default=DATA / "margin.json.gz")
    cli.add_argument("--run", action="store_true")
    args = cli.parse_args()
    if args.run:
        collect(args.output)
    else:
        for item in read(args.output):
            print(item)
