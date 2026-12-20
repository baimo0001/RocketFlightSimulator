"""Post-hoc sensitivity of the largest low-margin position residual to the reference."""

import argparse
import json
from pathlib import Path
import numpy as np

from rocket.kernel import _Flight
from tools.ci.fixed_gust import PROTOCOL, ROOT, metadata, write
from tools.research.mesh_shooting import flight, inputs
from tools.rules_dataset import digest
from tools.verify_mesh import state_at


def study(output):
    print("Frozen protocol", PROTOCOL, "post hoc reference sensitivity", flush=True)
    raw = json.loads((ROOT / "low_margin.json").read_bytes())
    if raw["protocol"] != PROTOCOL or digest(raw["rows"]) != raw["rows_sha256"]:
        raise ValueError("Changed archive")
    case = max(
        raw["rows"],
        key=lambda row: max(x["position_m"] for x in row["against_adaptive"]),
    )
    i = case["index"]
    p, m, env, target = inputs(i)
    if digest(p) != case["project_hash"] or env != case["env"]:
        raise ValueError("Changed input")
    times = np.arange(case["first_s"], case["last_s"] + 0.001, 0.037)
    if len(times) != case["sample_count"]:
        raise ValueError("Changed sample count")
    fixed = [
        state_at(flight(i, p, m, env, target, r)[1], times)[:3] for r in (1, 2, 4, 8)
    ]
    rows = []
    original = None
    for method, rtol in [("DOP853", 1e-10), ("DOP853", 1e-12), ("RK45", 1e-12)]:
        q = dict(
            p, solver=dict(p["solver"], method=method, rtol=rtol, atol=rtol * 0.01)
        )
        run = _Flight(
            q, m, dict(env, skip_risk=True), None, None, None, False, False, False
        )
        result = run.result(run.advance(True), None)
        if (
            result["status"] != "landed"
            or result["solver_id"] != method
            or result["calc_path"] != "compiled"
        ):
            raise ValueError("Reference failure")
        ref = state_at(run, times)[:3]
        if original is None:
            original = ref
        errors = [
            float(np.linalg.norm(x - ref, axis=0).max()) for x in [*fixed, original]
        ]
        rows.append(
            dict(
                method=method,
                rtol=rtol,
                atol=rtol * 0.01,
                nfev=result["nfev"],
                project_hash=digest(q),
                fixed_errors_m=errors[:4],
                delta_to_primary_m=errors[4],
            )
        )
        print(i, method, rtol, errors, flush=True)
    np.testing.assert_allclose(
        rows[0]["fixed_errors_m"][:3],
        [e["position_m"] for e in case["against_adaptive"]],
        rtol=1e-8,
        atol=1e-13,
    )
    write(
        output,
        dict(
            **metadata(),
            post_hoc=True,
            index=i,
            primary_sha256=raw["rows_sha256"],
            refinement=[1, 2, 4, 8],
            rows=rows,
            rows_sha256=digest(rows),
        ),
        exclusive=True,
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    study(cli.parse_args().output)
