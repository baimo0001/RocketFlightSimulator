"""Frozen 300-case gust qualification. Keep adaptive truth independent of candidate runs."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from itertools import combinations
import json
import math
import os
from pathlib import Path
import platform
import subprocess

import numpy as np
import scipy
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.numerics import with_preset
from rocket.project import validate_project
from tools.ci.paired_platforms import PLATFORMS
from tools.rules_dataset import digest
from tools.v2_invariants import fixture
from tools.verify_diagnostics import snapshot

PROTOCOL = "1075f3c830536f1b459c44d8972f628128ed2ef3"
ROOT = Path("validation/development/fixed_v2")
REFERENCE = ROOT / "adaptive.json"
INDICES = range(303000, 303300)
SYSTEMS = dict(
    zip(
        PLATFORMS,
        (("Windows", "AMD64"), ("Darwin", "arm64"), ("Darwin", "x86_64")),
        strict=True,
    )
)


def project(i):
    p = fixture(i, "matrix")
    p["attitude"]["physics"] = "standard"
    p["wind"]["gust_enabled"] = True
    p["recovery"]["mode"] = "apogee"
    p["solver"]["max_time_s"] = 180.0
    validate_project(p)
    return p


def adaptive(p):
    return dict(p, solver=dict(p["solver"], method="DOP853", rtol=1e-10, atol=1e-12))


def capture(i, reference):
    return capture_project(i, project(i), reference)


def capture_project(i, p, reference):
    """Run one explicit input. The CI generator still owns the canonical inputs."""
    q = adaptive(p) if reference else with_preset(p, "fixed")
    f = integrate_flight(q, build_motor(q), dict(skip_risk=True), retain_samples=False)
    row = snapshot(f)
    row.update(
        index=i,
        project_hash=digest(p),
        body_hash=digest(p["body"]),
        solver_hash=digest(q),
        apogee_m=f["summary"]["apogee_m"],
    )
    del row["metrics"]
    if not reference:
        row.update(
            state_dependent=f["state_dependent"], friction_nodes=f["friction_nodes"]
        )
    return row


def metadata():
    return dict(
        protocol=PROTOCOL,
        system=platform.system(),
        arch=platform.machine(),
        python=platform.python_version(),
        numpy=np.__version__,
        scipy=scipy.__version__,
        commit=os.getenv("GITHUB_SHA")
        or subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        run=os.getenv("GITHUB_RUN_ID"),
    )


def write(path, obj, exclusive=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x" if exclusive else "w", encoding="utf-8") as stream:
        json.dump(obj, stream, allow_nan=False, separators=(",", ":"))
        stream.write("\n")


def generate(path, workers, reference=False, *, indices=INDICES):
    data = metadata()
    print("Frozen protocol", PROTOCOL, "run", data, flush=True)
    if reference and (data["system"], data["arch"]) != SYSTEMS["macOS-arm64"]:
        raise ValueError("Freeze reference on native Apple Silicon only")
    data["rows"] = []
    with ProcessPoolExecutor(workers) as pool:
        for row in pool.map(partial(capture, reference=reference), indices):
            data["rows"].append(row)
            if len(data["rows"]) % 25 == 0:
                print("Completed", len(data["rows"]), flush=True)
    data["rows_sha256"] = digest(data["rows"])
    write(path, data, exclusive=reference)
    return data


def validate(data, name, reference=False, *, indices=INDICES):
    if data["protocol"] != PROTOCOL or (data["system"], data["arch"]) != SYSTEMS[name]:
        raise ValueError(("Protocol or native platform mismatch", name))
    rows = data["rows"]
    if digest(rows) != data["rows_sha256"] or [r["index"] for r in rows] != list(
        indices
    ):
        raise ValueError("Missing, changed, reordered or duplicate rows")
    if len({r["body_hash"] for r in rows}) != len(indices):
        raise ValueError("Duplicate geometry")
    for r in rows:
        i = r["index"]
        p = project(i)
        q = adaptive(p) if reference else with_preset(p, "fixed")
        if (r["project_hash"], r["solver_hash"], r["body_hash"]) != (
            digest(p),
            digest(q),
            digest(p["body"]),
        ):
            raise ValueError(("Changed input", i))
        if (r["calc_path"], r["solver_id"]) != (
            "compiled",
            "DOP853" if reference else "fixed-DOP853",
        ):
            raise ValueError(("Unexpected solver", i))
        if not reference and (
            r["state_dependent"] is not True or r["friction_nodes"] < 0
        ):
            raise ValueError(("Missing grid diagnostics", i))
        if (
            len(r["events"]) != len(r["times_s"])
            or not r["events"]
            or r["times_s"] != sorted(r["times_s"])
            or len(set(r["events"])) != len(r["events"])
            or not all(
                map(math.isfinite, [*r["times_s"], r["apogee_m"], *(r["xy"] or [])])
            )
        ):
            raise ValueError(("Bad trajectory", i))
    return rows


def difference(a, b):
    if a["index"] != b["index"] or a["project_hash"] != b["project_hash"]:
        raise ValueError("Mismatched pair")
    events = a["events"] == b["events"]
    landed = all(
        r["status"] == "landed"
        and r["xy"]
        and len(r["xy"]) == 2
        and r["events"][-1] == "landing"
        and "deployment" in r["events"]
        for r in (a, b)
    )
    time = (
        max(abs(x - y) for x, y in zip(a["times_s"], b["times_s"], strict=True)) * 1000
        if events
        else None
    )
    xy = 1000 * math.dist(a["xy"], b["xy"]) if landed else None
    height = 1000 * abs(a["apogee_m"] - b["apogee_m"])
    flags = a["flags"] == b["flags"]
    decisions = a["decisions"] == b["decisions"]
    passed = (
        landed
        and events
        and flags
        and decisions
        and xy < 1
        and time <= 1
        and height <= 1
    )
    return dict(
        index=a["index"],
        horizontal_mm=xy,
        apogee_mm=height,
        event_ms=time,
        landed=landed,
        events=events,
        flags=flags,
        decisions=decisions,
        passed=passed,
    )


def compare(left, right, *, indices=INDICES):
    deltas = [difference(a, b) for a, b in zip(left, right, strict=True)]
    if [d["index"] for d in deltas] != list(indices):
        raise ValueError("Expected every project in order")
    report = dict(
        n=len(deltas), failures=[r["index"] for r in deltas if not r["passed"]]
    )
    for key in ("horizontal_mm", "apogee_mm", "event_ms"):
        values = [(r[key], r["index"]) for r in deltas if r[key] is not None]
        report[key] = (
            dict(
                maximum=max(values)[0],
                worst=max(values)[1],
                p95=float(np.percentile([x for x, _ in values], 95)),
            )
            if values
            else None
        )
    for key in ("landed", "events", "flags", "decisions"):
        report[key + "_mismatches"] = [d["index"] for d in deltas if not d[key]]
    return report


def reference_rows():
    data = json.loads(REFERENCE.read_bytes())
    if (
        data["rows_sha256"]
        != "f5ef2197330d600dcaa6fb14ae9606f7c0dcbde690d6ae9868841e5b598d5cf2"
    ):
        raise ValueError("Frozen adaptive reference changed")
    return validate(data, "macOS-arm64", True)


def report(inputs):
    ref = reference_rows()
    candidates = {k: validate(data, k) for k, data in inputs.items()}
    if len({(d["run"], d["commit"]) for d in inputs.values()}) != 1:
        raise ValueError("Mixed runs")
    tables = {}
    for k, v in candidates.items():
        tables[k] = dict(
            **compare(ref, v),
            period_caps=sum(x["period_caps"] > 0 for x in v),
            retries=sum(x["period_retries"] > 0 for x in v),
            friction=sum(x["friction_nodes"] > 0 for x in v),
        )
    for a, b in combinations(candidates, 2):
        tables[a + "/" + b] = compare(candidates[a], candidates[b])
    return tables


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    action = cli.add_mutually_exclusive_group(required=True)
    action.add_argument("--platform", choices=PLATFORMS)
    action.add_argument("--collect", type=Path)
    action.add_argument("--replay", type=Path)
    action.add_argument("--freeze", action="store_true")
    cli.add_argument("--workers", type=int, default=3)
    args = cli.parse_args()
    print("Frozen protocol", PROTOCOL, flush=True)
    if args.freeze:
        validate(generate(args.output, args.workers, True), "macOS-arm64", True)
        raise SystemExit(0)
    if args.collect:
        cases = {
            name: json.loads((args.collect / (name + ".json")).read_bytes())
            for name in PLATFORMS
        }
    elif args.replay:
        cases = {"macOS-arm64": json.loads(args.replay.read_bytes())}
    else:
        cases = {args.platform: generate(args.output, args.workers)}
    comparison = report(cases)
    write(
        args.output.with_suffix(".summary.json") if args.platform else args.output,
        dict(protocol=PROTOCOL, comparisons=comparison),
    )
    print(json.dumps(comparison, allow_nan=False), flush=True)
    if any(row["failures"] for row in comparison.values()):
        raise SystemExit(1)
