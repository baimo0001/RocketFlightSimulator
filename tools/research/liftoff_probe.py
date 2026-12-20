"""Post-hoc split of only the first cells around the 1 µm liftoff event."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np

from rocket import fixed
from rocket.kernel import _Flight
from tools.ci.fixed_gust import ROOT
from tools.research.mesh_shooting import flight, inputs
from tools.research.review21 import DATA, read, save, start
from tools.rules_dataset import digest
from tools.verify_mesh import state_at


def variant(start_cells, split, params, times, ref):
    solve, mesh = fixed.solve, fixed.mesh
    touched = []

    def local(point, t, end, state, events, guided, phase, *args, **kwargs):
        def knots(begin, finish, step, gust):
            ts = mesh(begin, finish, step, gust)
            if begin == t and phase == "boost" and 0 <= state[2] <= 1.01e-6:
                side = "before" if state[2] == 0 else "after"
                if side in start_cells:
                    touched.append(side)
                    return np.r_[
                        np.linspace(ts[0], ts[1], split, endpoint=False), ts[1:]
                    ]
            return ts

        with patch.object(fixed, "mesh", knots):
            return solve(point, t, end, state, events, guided, phase, *args, **kwargs)

    with patch.object(fixed, "solve", local):
        info, run = flight(304007, *params, 1)
    if touched != start_cells:
        raise ValueError("Missed selected segment")
    delta = np.linalg.norm(state_at(run, times)[:3] - ref, axis=0)
    return dict(
        cells=touched,
        split=split,
        peak_nm=float(max(delta) * 1e9),
        first_nm=float(delta[0] * 1e9),
        friction_nodes=info["friction_nodes"],
        nfev=info["nfev"],
    )


def collect(path):
    meta = start()
    frozen = json.loads((ROOT / "low_margin.json").read_bytes())
    (case,) = [x for x in frozen["rows"] if x["index"] == 304007]
    params = inputs(304007)
    p, m, env, _ = params
    if digest(p) != case["project_hash"] or env != case["env"]:
        raise ValueError("Changed input")
    times = np.arange(case["first_s"], case["last_s"] + 0.001, 0.037)
    q = dict(p, solver=dict(p["solver"], method="DOP853", rtol=1e-12, atol=1e-14))
    run = _Flight(
        q, m, dict(env, skip_risk=True), None, None, None, False, False, False
    )
    if run.result(run.advance(True), None)["status"] != "landed":
        raise ValueError("Invalid reference")
    ref = state_at(run, times)[:3]
    rows = [variant([], 1, params, times, ref)]
    for split in (4, 16, 64):
        for cells in (["before"], ["after"], ["before", "after"]):
            rows.append(variant(cells, split, params, times, ref))
    save(path, dict(meta, post_hoc=True), rows)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, default=DATA / "liftoff.json.gz")
    cli.add_argument("--run", action="store_true")
    args = cli.parse_args()
    if args.run:
        collect(args.output)
    for row in read(args.output):
        print(row)
