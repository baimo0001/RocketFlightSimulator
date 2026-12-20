"""Revisit two known discontinuity outliers without rerunning the retired mesh."""

import argparse
import gzip
import json
import math
import os
from pathlib import Path
from unittest.mock import patch

from rocket import kernel
from rocket.motor import build_motor
from rocket.numerics import with_preset
from tools.ci.fixed_gust import PROTOCOL, ROOT, metadata
from tools.research.mesh_followup import project
from tools.rules_dataset import digest
from tools.v2_invariants import fixture
from tools.verify_diagnostics import snapshot


def trace(p, pure):
    accepted = kernel._Diagnostics.accept
    neighbours = []

    def capture(diag, t, sol, ts, ys, details, on_rail, rotational):
        if rotational:
            for ti, d in zip(ts, details, strict=True):
                if d["frequency_adjacent_discontinuity"]:
                    neighbours.append(
                        dict(
                            time_s=float(ti),
                            alpha_deg=math.degrees(d["alpha"]),
                            mach=d["mach"],
                            frequency_rad_s=d["natural_frequency"],
                        )
                    )
        return accepted(diag, t, sol, ts, ys, details, on_rail, rotational)

    with (
        patch.object(kernel._Diagnostics, "accept", capture),
        patch.dict(os.environ, NEBULA_PURE_PYTHON="1" if pure else "0"),
    ):
        f = kernel.integrate_flight(
            p, build_motor(p), dict(skip_risk=True), retain_samples=False
        )
    output = snapshot(f)
    if output["calc_path"] != ("python" if pure else "compiled"):
        raise ValueError("Unexpected kernel backend")
    summary = f["summary"]
    marker = summary["frequency_adjacent_discontinuity"]
    if (
        marker != bool(neighbours)
        or summary["max_rotation_step_period_fraction"] > 0.05
    ):
        raise ValueError("Inconsistent discontinuity marker or period limit")
    return dict(
        backend=output["calc_path"],
        solver=output["solver_id"],
        status=output["status"],
        peak_rad_s=summary["max_natural_frequency_rad_s"],
        frequency_adjacent_discontinuity=marker,
        accepted_hits=len(neighbours),
        largest_hit=max(neighbours, key=lambda r: r["frequency_rad_s"], default=None),
        period_fraction=summary["max_rotation_step_period_fraction"],
        caps=f["period_caps"],
        retries=f["period_retries"],
        nfev=f["nfev"],
    ), output


def measure(index, p, archive, preset):
    if archive["project_hash"] != digest(p):
        raise ValueError("Archived project changed")
    old = archive[preset]
    current = with_preset(p, preset) if index == 473 else p
    paths = []
    for pure in (False, True):
        row, record = trace(current, pure)
        row["same_order_status_flags_decisions"] = all(
            record[k] == old[k] for k in ("events", "status", "flags", "decisions")
        )
        row["landing_shift_mm"] = 1000 * math.dist(record["xy"], old["xy"])
        row["largest_event_shift_ms"] = 1000 * max(
            abs(a - b) for a, b in zip(record["times_s"], old["times_s"], strict=True)
        )
        paths.append(row)
    return dict(
        index=index,
        preset=preset,
        project_sha256=digest(current),
        archived_peak_rad_s=old["metrics"]["max_natural_frequency_rad_s"],
        archived_caps=old["period_caps"],
        archived_retries=old["period_retries"],
        paths=paths,
    )


def replay():
    meta = metadata()
    print("Frozen protocol", PROTOCOL, "run", meta, flush=True)
    old224 = json.loads(
        gzip.decompress(
            (ROOT.parent / "mesh_followup/boundary_local.json.gz").read_bytes()
        )
    )["rows"]
    old473 = json.loads(
        gzip.decompress((ROOT.parent / "review/matrix.json.gz").read_bytes())
    )
    row224 = next(r for r in old224 if r["index"] == 224)
    row473 = next(r for r in old473 if r["index"] == 473)
    matrix = fixture(473, "matrix")
    meta["post_hoc"] = True
    meta["cases"] = [
        measure(224, project(224), row224, "reference"),
        measure(473, matrix, row473, "reference"),
        measure(473, matrix, row473, "fast"),
    ]
    return meta


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    output = parser.parse_args().output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(replay(), indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
