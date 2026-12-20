"""Recheck the original 60 paired OpenRocket designs after the gust clock change.

By default only verifies the archive and recomputes scores. With --output, run the
simulator again. Adding --jar also starts two independent OpenRocket batches.
"""

import argparse
from concurrent.futures import ProcessPoolExecutor
import csv
from functools import partial
import gzip
import hashlib
import json
import math
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from scipy.integrate import solve_ivp

from rocket import recovery23
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from tools import v2_recovery_replay as replay
from tools.rail_coefficients import JAR_ID
from tools.rail_manifest import runtime, sha
from tools.research.review_platforms import matches
from tools.rules_dataset import ROOT, canonical, digest, verify_fingerprint, write_json
from tools.v2_audit import ARCHIVE, check, read_locked, release_file
from tools.v2_grid import reference
from tools.validation_design import properties, vector_labels

DATA = ROOT / "validation/development/gust_external"
SNAPSHOT = ROOT / "validation/v2_diagnostics/deployment_states.json"
JAVA = "tools/OpenRocketReference.java"
PROTOCOL = "1075f3c830536f1b459c44d8972f628128ed2ef3"
SOURCES = ("frozen", "repeat_1", "repeat_2")


def inputs():
    protocol, result, rows = read_locked()
    entries = json.loads(gzip.decompress((ARCHIVE / "reference.json.gz").read_bytes()))
    snapshot = json.loads(SNAPSHOT.read_bytes())
    verify_fingerprint(snapshot)
    check(
        snapshot["protocol"] == protocol["sha256"]
        and snapshot["observations"] == result["rows_sha256"]
        and snapshot["threshold_s"] == 0.05
        and snapshot["metric"] == "p95_abs_s",
        "Changed deployment snapshot",
    )
    check(len(entries) == 120 and len({e["geometry"] for e in entries}) == 60, "Cohort")
    for e in entries:
        w = e["project"]["wind"]
        check(
            w["gust_enabled"]
            and w["gust_fraction"] > 0
            and w["speed_m_s"] > 0
            and w["gust_step_s"] == 0.25
            and e["project"]["solver"]["max_step_s"] == 0.04
            and e["runtime"]["jar_sha256"] == JAR_ID,
            e["id"],
        )
    return protocol, rows, entries, snapshot


def design(entries):
    return [
        {k: v for k, v in e.items() if k not in ("events", "reference", "runtime")} for e in entries
    ]


def pack_external(entries, actual, folder):
    check(design(entries) == design(actual), "Changed OpenRocket inputs")
    records = []
    for base, e in zip(entries, actual, strict=True):
        meta = e["runtime"]
        check(
            meta["properties_sha256"] == base["runtime"]["properties_sha256"]
            and meta["checks"] == base["runtime"]["checks"]
            and meta["jar_sha256"] == JAR_ID
            and meta["openrocket"] == "23.09",
            "OpenRocket input or checks differ",
        )
        file = folder / e["id"] / "deployment-states.csv"
        with file.open(encoding="utf-8-sig") as stream:
            row = next(csv.DictReader(stream))
        check(float(row["on_rail"]) == 0.0, "Unexpected deployed state on guide")
        state = {k: float(row[k]) for k in ("time_s", *replay.FIELDS)}
        records.append(
            dict(
                id=e["id"],
                properties_sha256=meta["properties_sha256"],
                checks=meta["checks"],
                events=e["events"],
                reference=e["reference"],
                state=state,
                log_sha256=sha(file),
            )
        )
    host = {
        k: v for k, v in actual[0]["runtime"].items() if k not in ("checks", "properties_sha256")
    }
    return dict(runtime=host, rows=records)


def run_external(jar, entries, protocol, workers):
    check(sha(jar) == JAR_ID, "Expected the frozen OpenRocket 23.09 JAR")
    source = release_file(JAVA).read_bytes().replace(b"\r\n", b"\n")
    check(hashlib.sha256(source).hexdigest() == protocol["files"][JAVA], "Reference helper")
    for e in entries:
        content = properties(e) + "rail_trace_end_s=0.001\n"
        check(
            hashlib.sha256(content.encode()).hexdigest() == e["runtime"]["properties_sha256"],
            "Changed wind series or properties",
        )
    result = {}
    with TemporaryDirectory() as work:
        root = Path(work)
        file = root / "OpenRocketReference.java"
        file.write_bytes(source)
        subprocess.run(
            [
                "javac",
                "--release",
                "17",
                "-encoding",
                "UTF-8",
                "-cp",
                str(jar),
                "-d",
                str(root),
                str(file),
            ],
            check=True,
        )
        for name in SOURCES[1:]:
            folder = root / name
            rows = reference(design(entries), folder, jar, root, workers=workers)
            result[name] = pack_external(entries, rows, folder)
    return result


def adaptive_descent(rhs, start, end, state, step, rtol):
    """Independent time integration of the same descent forces, restarting at wind knots."""

    def landing(t, y):
        return y[2]

    landing.terminal = True
    landing.direction = -1
    t = start
    for k in range(math.floor(start / step) + 1, math.ceil(end / step) + 1):
        edge = min(end, k * step)
        segment = solve_ivp(
            rhs, (t, edge), state, method="DOP853", rtol=rtol, atol=rtol / 100, events=landing
        )
        check(segment.success, "Adaptive descent failed")
        if segment.t_events[0].size:
            return [*segment.y[:2, -1].tolist(), float(segment.t[-1])]
        t, state = edge, segment.y[:, -1]
    raise ValueError("Missing adaptive landing")


def local_flight(case):
    entry, previous, refs = case
    project = entry["project"]
    clock = dict(
        gust_step_s=project["wind"]["gust_step_s"], max_step_s=project["solver"]["max_step_s"]
    )
    descent = recovery23.descent
    control = {}

    def observe(rhs, start, end, y, names, cancel, **options):
        check(not control and options == clock, "Wrong clock or repeated final descent")
        old = descent(rhs, start, end, y, names, cancel)
        new = descent(rhs, start, end, y, names, cancel, **options)
        check(
            old.t_events[names.index("landing")] and new.t_events[names.index("landing")],
            "Missing landing",
        )
        check(np.max(np.diff(new.t)) <= clock["max_step_s"] + 1e-12, "Step too long")
        control.update(
            entry=[start, *y[:6].tolist()],
            dop853=adaptive_descent(rhs, start, end, y, clock["gust_step_s"], 1e-10),
            dop853_tight=adaptive_descent(rhs, start, end, y, clock["gust_step_s"], 1e-12),
            old_east_m=float(old.y[0, -1]),
            old_north_m=float(old.y[1, -1]),
            old_t_land=float(old.t[-1]),
            old_steps=old.nfev,
            new_steps=new.nfev,
        )
        return new

    with patch.object(recovery23, "descent", observe):
        f = integrate_flight(
            project, build_motor(project), environment={"skip_risk": True}, retain_samples=False
        )
    check(f["status"] == "landed" and control, "Missing compatibility descent")
    summary = f["summary"]
    matched = {}
    # The archived post-hoc routine calls descent without the wind clock.
    # Route only the last segment through the production clock for this comparison.
    for name, ref in refs.items():
        e = dict(entry, events=ref["events"])
        with patch.object(replay, "descent", partial(descent, **clock)):
            item = replay.matched_descent(e, previous, ref["state"])
        matched[name] = float(item["matched_delta_s"])
    return dict(
        id=entry["id"],
        input_sha256=digest(project),
        solver_id=f["solver_id"],
        calc_path=f["calc_path"],
        apogee_m=summary["apogee_m"],
        east_m=f["east_m"],
        north_m=f["north_m"],
        t_dep=summary["deployment_time_s"],
        t_land=summary["flight_time_s"],
        matched_delta_s=matched,
        **control,
    )


def pairs(entries, original, snapshot, external):
    check(set(external) == set(SOURCES[1:]), "Missing reference repeat")
    for batch in external.values():
        host = batch["runtime"]
        check(host["jar_sha256"] == JAR_ID and host["openrocket"] == "23.09", "JAR identity")
        check(len(batch["rows"]) == len(entries), "Incomplete reference")
    for i, (e, row) in enumerate(zip(entries, original, strict=True)):
        refs = {"frozen": dict(e, **snapshot["states"][e["id"]])}
        for name, batch in external.items():
            r = batch["rows"][i]
            check(
                r["id"] == e["id"]
                and r["properties_sha256"] == e["runtime"]["properties_sha256"]
                and r["checks"] == e["runtime"]["checks"]
                and set(r["events"]) == set(e["events"]),
                "Changed matching checks or events",
            )
            check(
                r["events"]["RECOVERY_DEVICE_DEPLOYMENT"]
                <= r["state"]["time_s"]
                < r["events"]["GROUND_HIT"],
                "Invalid deployed state",
            )
            refs[name] = r
        yield e, row, refs


def errors(app, ref, direction):
    r, events = ref["reference"], ref["events"]
    labels = vector_labels(app["apogee_m"], app["east_m"], app["north_m"], r, direction)
    radius = labels["reference_radius_m"]
    duration = events["GROUND_HIT"] - events["RECOVERY_DEVICE_DEPLOYMENT"]
    check(radius > 0 and duration > 0 and 0 < app["t_dep"] < app["t_land"], "Invalid interval")
    return dict(
        vector_pct=100 * labels["vector_error_m"] / radius,
        along_pct=100 * labels["along_error_m"] / radius,
        height_pct=100 * labels["apogee_error_fraction"],
        descent_abs_s=abs(app["t_land"] - app["t_dep"] - duration),
    )


def score(rows, limits):
    def values(key):
        return np.array([r[key] for r in rows], dtype=float)

    v, t = values("vector_pct"), values("descent_abs_s")
    threshold = limits["abs_duration_max_exclusive_s"]
    result = dict(
        n=len(rows),
        vector_p95_pct=float(np.percentile(v, 95)),
        vector_max_pct=float(max(v)),
        vector_worst=rows[int(np.argmax(v))]["id"],
        apogee_p95_pct=float(np.percentile(values("height_pct"), 95)),
        median_along_pct=float(np.median(values("along_pct"))),
        abs_duration_p95_s=float(np.percentile(t, 95)),
        abs_duration_max_s=float(max(t)),
        duration_worst=rows[int(np.argmax(t))]["id"],
        duration_pass=int(np.sum(t < threshold)),
    )
    checks = {
        k: result[k] <= limits[k] for k in ("vector_p95_pct", "vector_max_pct", "apogee_p95_pct")
    }
    checks.update(
        duration=result["abs_duration_max_s"] < threshold,
        along=abs(result["median_along_pct"]) <= limits["abs_median_along_pct"],
    )
    return dict(result, checks=checks)


def matched_passes(p95_s, limit_s):
    """The archived post-hoc P95 gate is inclusive. The full-flight limit is strict."""
    return bool(p95_s <= limit_s)


def compare(cases, local, name, criteria, post_limit):
    rows, old_clock, matched, ref_d, ref_t = [], [], [], [], []
    for (e, old, refs), r in zip(cases, local, strict=True):
        check(
            e["id"] == r["id"]
            and old["input_sha256"] == r["input_sha256"]
            and r["solver_id"] == "LSODA+descent23"
            and r["calc_path"] == "compiled"
            and set(r["matched_delta_s"]) == set(SOURCES)
            and r["entry"][0] >= r["t_dep"] - 1e-12
            and r["new_steps"] > 0
            and r["old_steps"] > 0,
            "Case or solver mismatch",
        )
        ref = refs[name]
        direction = e["project"]["wind"]["direction_deg"]
        rows.append(dict(id=e["id"], **errors(r, ref, direction)))
        control = dict(r, east_m=r["old_east_m"], north_m=r["old_north_m"], t_land=r["old_t_land"])
        old_clock.append(dict(id=e["id"], **errors(control, ref, direction)))
        matched.append(abs(r["matched_delta_s"][name]))
        ref_d.append(
            math.dist(
                [e["reference"][k] for k in ("east_m", "north_m")],
                [ref["reference"][k] for k in ("east_m", "north_m")],
            )
        )
        ref_t.append(abs(e["events"]["GROUND_HIT"] - ref["events"]["GROUND_HIT"]))
    p95 = float(np.percentile(matched, 95))
    return dict(
        current=score(rows, criteria),
        old_clock_control=score(old_clock, criteria),
        post_hoc_matched=dict(
            p95_s=p95,
            max_s=max(matched),
            passed=matched_passes(p95, post_limit),
            outside=sum(t >= post_limit for t in matched),
        ),
        reference_drift=dict(
            max_m=max(ref_d), max_s=max(ref_t), changed_xy=sum(x != 0 for x in ref_d)
        ),
    )


def adaptive_check(rows):
    errors, horizontal = {}, {}
    for name in ("old", "new", "dop853"):
        dx, dt = [], []
        for r in rows:
            prefix = "old_" if name == "old" else ""
            endpoint = (
                r["dop853"]
                if name == "dop853"
                else [r[prefix + k] for k in ("east_m", "north_m", "t_land")]
            )
            fine = r["dop853_tight"]
            dx.append(math.dist(endpoint[:2], fine[:2]))
            dt.append(abs(endpoint[2] - fine[2]))
        horizontal[name] = dx
        errors[name] = dict(
            p95_m=float(np.percentile(dx, 95)),
            max_m=max(dx),
            p95_s=float(np.percentile(dt, 95)),
            max_s=max(dt),
        )
    errors["improved_xy"] = sum(
        now < old for now, old in zip(horizontal["new"], horizontal["old"], strict=True)
    )
    return errors


def repeat_drift(external):
    a, b = (external[k]["rows"] for k in SOURCES[1:])
    dx, dt = [], []
    for x, y in zip(a, b, strict=True):
        dx.append(
            math.dist(
                [x["reference"][k] for k in ("east_m", "north_m")],
                [y["reference"][k] for k in ("east_m", "north_m")],
            )
        )
        dt.append(abs(x["events"]["GROUND_HIT"] - y["events"]["GROUND_HIT"]))
    return dict(changed_xy=sum(d != 0 for d in dx), max_m=max(dx), max_s=max(dt))


def previous_development(entries, current, criteria):
    """The input commit already contained the repaired clock. Keep it separate from v2.0.0."""
    previous = json.loads(gzip.decompress((DATA / "prior_486a3b7.json.gz").read_bytes()))
    verify_fingerprint(previous)
    check(previous["commit"] == "486a3b77a020207b9c2b893c28470f3731299f7d", "Prior revision")
    rows, dx, dt = [], [], []
    for e, a, b in zip(entries, previous["observations"], current, strict=True):
        check(e["id"] == a["id"] and a["input_sha256"] == b["input_sha256"], "Prior inputs")
        rows.append(dict(id=e["id"], **errors(a, e, e["project"]["wind"]["direction_deg"])))
        dx.append(math.hypot(a["east_m"] - b["east_m"], a["north_m"] - b["north_m"]))
        dt.append(abs(a["t_land"] - b["t_land"]))
    return dict(
        commit=previous["commit"],
        sha256=previous["sha256"],
        frozen=score(rows, criteria),
        max_change_m=max(dx),
        max_change_s=max(dt),
    )


def summarize(raw):
    protocol, original, entries, snapshot = inputs()
    check(
        raw["protocol_commit"] == PROTOCOL
        and raw["original_protocol"] == protocol["sha256"]
        and raw["deployment_snapshot"] == snapshot["sha256"],
        "Protocol identity",
    )
    cases = list(pairs(entries, original, snapshot, raw["external"]))
    checks = {
        k: compare(cases, raw["local"], k, protocol["thresholds"], snapshot["threshold_s"])
        for k in SOURCES
    }
    return dict(
        raw_sha256=digest(raw),
        source_commit=raw["source_commit"],
        clean_rocket_tree=raw["clean_rocket_tree"],
        protocol_commit=PROTOCOL,
        original_protocol=protocol["sha256"],
        configurations=60,
        trials=120,
        gust_step_s=0.25,
        max_step_s=0.04,
        limits=protocol["thresholds"],
        matched_p95_limit_s=snapshot["threshold_s"],
        historical=score(original, protocol["thresholds"]),
        prior_development=previous_development(entries, raw["local"], protocol["thresholds"]),
        between_external_runs=repeat_drift(raw["external"]),
        same_entry_vs_dop853_tight=adaptive_check(raw["local"]),
        comparisons=checks,
    )


def sources():
    return {
        path.name: sha(path)
        for ext in ("*.py", "*.pyx", "*.pxi")
        for path in sorted((ROOT / "rocket").glob(ext))
    }


def save(output, external, workers):
    protocol, original, entries, snapshot = inputs()
    cases = list(pairs(entries, original, snapshot, external))
    source = sources()
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    clean = not subprocess.check_output(["git", "status", "--porcelain", "--", "rocket"], cwd=ROOT)
    print("Running development source", head, "clean rocket tree", clean, flush=True)
    with ProcessPoolExecutor(workers) as pool:
        local = list(pool.map(local_flight, cases))
    check(source == sources(), "Source changed during simulation. Use a stable checkout.")
    raw = dict(
        protocol_commit=PROTOCOL,
        original_protocol=protocol["sha256"],
        deployment_snapshot=snapshot["sha256"],
        runtime=runtime(),
        source_commit=head,
        clean_rocket_tree=clean,
        source_sha256=source,
        local=local,
        external=external,
    )
    report = summarize(raw)
    output.mkdir(exist_ok=False, parents=True)
    (output / "measurements.json.gz").write_bytes(gzip.compress(canonical(raw), mtime=0))
    write_json(output / "report.json", report)
    return report


def load(path):
    raw = json.loads(gzip.decompress((path / "measurements.json.gz").read_bytes()))
    report = json.loads((path / "report.json").read_bytes())
    check(matches(report, summarize(raw)), "Changed observations or summary")
    return raw, report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=DATA)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--jar", type=Path)
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args()
    protocol, _, entries, _ = inputs()
    print(
        "Frozen protocol commit",
        PROTOCOL,
        "original protocol SHA256",
        protocol["sha256"],
        flush=True,
    )
    if args.jar and not args.output:
        parser.error("--jar requires a new --output directory")
    if args.output:
        check(not args.output.exists(), "Use a new output directory")
        external = (
            run_external(args.jar.resolve(), entries, protocol, args.workers)
            if args.jar
            else load(args.archive)[0]["external"]
        )
        report = save(args.output, external, args.workers)
    else:
        _, report = load(args.archive)
    print(json.dumps(report, indent=2))
