"""Audit nonzero negative-margin integrals outside the original 1,000-project population."""

import argparse
import json
import os
from pathlib import Path
from unittest.mock import patch

from rocket.kernel import integrate_flight
from rocket.numerics import with_preset
from tools.rules_dataset import digest
from tools.verify_diagnostics import compare, snapshot
from tools.verify_mesh import settings

KEY = "negative_margin_exposure_cal_pa_s"


def experiment(i):
    kind, p, motor, env = settings(i)
    if kind != "unstable":
        raise ValueError("Expected negative static margin")
    p["solver"].update(method="LSODA", atol=1e-9)
    p = with_preset(p, "reference")
    row = dict(index=i, project_hash=digest(p), env=env)
    for label in ("reference", "fast", "python"):
        pure = label == "python"
        project = p if pure else with_preset(p, label)
        with patch.dict(os.environ, NEBULA_PURE_PYTHON="1" if pure else "0"):
            result = integrate_flight(
                project, motor, dict(env, skip_risk=True), retain_samples=False
            )
        row[label] = snapshot(result)
    return row


def summarize(rows):
    if [r["index"] for r in rows] != list(range(120, 140)):
        raise ValueError("Use the entire negative-margin group")
    for r in rows:
        for k in ("reference", "fast", "python"):
            v = r[k]
            if (
                v["calc_path"] != ("python" if k == "python" else "compiled")
                or v["solver_id"] != "LSODA"
                or not v["metrics"][KEY] > 0
            ):
                raise ValueError(("Missing nonzero exposure or wrong backend", r["index"], k))
    return {k: compare(rows, k) for k in ("python", "fast")}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    rows = [experiment(i) for i in range(120, 140)]
    summary = summarize(rows)
    args.output.write_text(json.dumps(dict(rows=rows, summary=summary), allow_nan=False))
    for name, group in summary.items():
        print(name, group["diagnostics"][KEY], group["flag_flip_indices"], group["landing_mm"])
