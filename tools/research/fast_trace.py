"""One-off LSODA step replay of the largest v3.0 candidate/release deltas."""

import argparse
import gzip
import json
import math
import os
from pathlib import Path
import platform
from unittest.mock import patch

from scipy.integrate import LSODA

from rocket.dispersion import iter_sample_inputs
from rocket.kernel import _Flight, integrate_flight
from rocket.motor import build_motor
from rocket.numerics import with_preset
from rocket.project import default_project
from tools.ci.fixed_gust import metadata
from tools.rules_dataset import digest, write_json
from tools.v2_invariants import fixture
from tools.verify_diagnostics import WIND_SEED

ARCHIVE = Path("validation/development/v31/fast_cases.json")
FIELDS = ("segment", "phase", "t", "h", "state")


def inputs(case, winds):
    i = case["index"]
    if case["suite"] == "wind":
        p = default_project()
        p["body"]["drag_model"] = "geometry"
        p["wind"].update(speed_m_s=5.0, gust_enabled=bool(i % 2))
        env = winds[i]
    else:
        p, env = fixture(i, "matrix"), {}
    if digest(p) != case["project_hash"] or digest(env) != case["input_hash"]:
        raise ValueError(("Input drift", i))
    return with_preset(p, "fast"), dict(env, skip_risk=True)


def trace(p, env):
    # Capture the actual accepted LSODA steps, before solve_ivp clips a terminal
    # step to a root. Keep only the final attempt after any period-cap retries.
    step, solve, integrate = LSODA.step, _Flight.solve, _Flight.integrate
    steps, current = [], []
    segment = 0

    def accepted(solver):
        t = solver.t
        status = step(solver)
        current.append([solver.t, solver.t - t, solver.y.tolist()])
        return status

    def attempt(*args, **kwargs):
        current.clear()
        return integrate(*args, **kwargs)

    def segment_solve(self, target, phase, on_rail, *args):
        nonlocal segment
        result = solve(self, target, phase, on_rail, *args)
        steps.extend([[segment, "rail" if on_rail else phase, *row] for row in current])
        segment += 1
        return result

    with (
        patch.object(LSODA, "step", accepted),
        patch.object(_Flight, "solve", segment_solve),
        patch.object(_Flight, "integrate", attempt),
    ):
        f = integrate_flight(p, build_motor(p), env, retain_samples=False)
    if (
        not steps
        or f["solver_id"] != "LSODA"
        or f["calc_path"] != "compiled"
        or f["status"] != "landed"
    ):
        raise ValueError("Wrong solver or incomplete flight")
    return dict(
        steps=steps,
        xy=[f["east_m"], f["north_m"]],
        events=[e["event"] for e in f["events"]],
        wind=p["wind"]["mode"],
    )


def capture(path, matrix_only=False):
    cases = json.loads(ARCHIVE.read_bytes())["cases"]
    winds = list(
        iter_sample_inputs(dict(seed=WIND_SEED, trials=1000, wind_speed_mean_m_s=5.0))
    )
    machine = metadata()
    machine.pop("protocol")
    machine.update(
        cpu=platform.processor(),
        libc=platform.libc_ver(),
        tunables=os.getenv("GLIBC_TUNABLES"),
        openblas_coretype=os.getenv("OPENBLAS_CORETYPE"),
        disabled_features=os.getenv("NPY_DISABLE_CPU_FEATURES"),
    )
    data = {}
    for c in cases:
        if matrix_only and c["suite"] == "wind":
            continue
        key = f"{c['suite']}-{c['index']}"
        r = trace(*inputs(c, winds))
        data[key] = dict(
            r,
            input_hash=c["input_hash"],
            project_hash=c["project_hash"],
            archive_mm=[1000 * math.dist(x, r["xy"]) for x in c["xy"]],
        )
        print(key, len(r["steps"]), data[key]["archive_mm"], flush=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf8") as stream:
        json.dump(
            dict(machine=machine, fields=FIELDS, cases=data), stream, allow_nan=False
        )


def compare(a, b):
    if any(a[k] != b[k] for k in ("input_hash", "project_hash", "events", "wind")):
        raise ValueError("Different inputs or event orders")
    first = {}
    for i, (left, right) in enumerate(zip(a["steps"], b["steps"], strict=False), 1):
        for name, differs in (
            ("state", left[4] != right[4]),
            ("step", left[2:4] != right[2:4]),
            ("step_1ns", abs(left[3] - right[3]) > 1e-9),
        ):
            if differs and name not in first:
                first[name] = dict(index=i, a=left, b=right)
    if not first and len(a["steps"]) != len(b["steps"]):
        raise ValueError("Missing tail")
    return dict(
        wind=a["wind"],
        delta_mm=math.dist(a["xy"], b["xy"]) * 1000,
        archive_mm=[a["archive_mm"], b["archive_mm"]],
        lengths=[len(r["steps"]) for r in (a, b)],
        first=first,
    )


def analyze(paths, output):
    a, b = [json.loads(gzip.decompress(path.read_bytes())) for path in paths]
    if a["cases"].keys() != b["cases"].keys() or not a["cases"]:
        raise ValueError("Case mismatch")
    rows = {k: compare(v, b["cases"][k]) for k, v in a["cases"].items()}
    for key, r in rows.items():
        print(
            key,
            r["wind"],
            round(r["delta_mm"], 8),
            r["archive_mm"],
            {k: (v["index"], v["a"][1:4], v["a"][4][2]) for k, v in r["first"].items()},
        )
    write_json(
        output, dict(machines=[a["machine"], b["machine"]], fields=FIELDS, cases=rows)
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument("--compare", type=Path, nargs=2)
    cli.add_argument(
        "--matrix-only",
        action="store_true",
        help="Skip OS-dependent trigonometric wind draws",
    )
    args = cli.parse_args()
    if args.compare:
        analyze(args.compare, args.output)
    else:
        capture(args.output, args.matrix_only)
