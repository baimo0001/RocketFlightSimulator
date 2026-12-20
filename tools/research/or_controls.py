"""Cap only the OR 23.09 recovery step, or repeat one original input per JVM.

Offline by default. Live controls require the frozen upstream source and JAR.
The source, class files, and JVM logs are temporary and never included in a build.
"""

import argparse
from concurrent.futures import ProcessPoolExecutor
import gzip
from itertools import combinations
import json
import math
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from tools.ci.fixed_gust import metadata
from tools.research import gust_external as ex
from tools.research.descent_scale import matched
from tools.rules_dataset import canonical, digest

PROTOCOL = "7a1cc4baae0566ae3dd40f7d9becc30993aab859"
LANDING_PROTOCOL = "8ebd6f4e21d467d3ae9f9bf8d96cceeaf9e191ea"
SOURCE = "ebfc0fc47edf246b33efae740e085ab8a6d2b4ab1ebf22400ed922879582d898"
CLASS = "net.sf.openrocket.simulation.AbstractEulerStepper"
CAPS = ("0.5", "0.04", "0.01", "0.005", "0.0025")
LANDING_CAPS = (*CAPS, "0.001")
IDS = ("prospective_40_matched", "prospective_26_geometry", "prospective_01_matched")
DATA = ex.DATA.parent / "controls"
SAME, FRESH = "same", "fresh"


def compile_classes(root, jar, protocol, source=None, cap=None, landing=False):
    root.mkdir()
    helper = root / "OpenRocketReference.java"
    helper.write_bytes(ex.release_file(ex.JAVA).read_bytes().replace(b"\r\n", b"\n"))
    ex.check(ex.sha(helper) == protocol["files"][ex.JAVA], "Changed Java helper")
    files = [helper]
    info = dict(helper_sha256=ex.sha(helper))
    if cap:
        ex.check(
            ex.sha(source) == SOURCE and cap in (LANDING_CAPS if landing else CAPS),
            "Unexpected source or cap",
        )
        text = source.read_text(encoding="utf-8")
        if landing:
            key = "double timeStep = RECOVERY_TIME_STEP;"
            change = f"double timeStep = this instanceof BasicLandingStepper ? {cap} : RECOVERY_TIME_STEP;"
            info["landing_only"] = True
        else:
            key = "RECOVERY_TIME_STEP = 0.5;"
            change = f"RECOVERY_TIME_STEP = {cap};"
        ex.check(text.count(key) == 1, "Missing recovery constant")
        patched = root / "AbstractEulerStepper.java"
        patched.write_bytes(text.replace(key, change).encode())
        files.append(patched)
        info.update(
            source_sha256=SOURCE, patched_sha256=ex.sha(patched), cap_s=float(cap)
        )
    subprocess.run(
        [
            "javac",
            "--release",
            "17",
            "-encoding",
            "UTF-8",
            "-cp",
            jar,
            "-d",
            root,
            *files,
        ],
        check=True,
    )
    if cap:
        info["class_sha256"] = ex.sha(root / (CLASS.replace(".", "/") + ".class"))
    return info


def capture(root, jar, classes, entries, workers, *, interpreted=False, upstream=False):
    """Use the same batching, prefs isolation, mass/axis checks and helper as the original."""
    root.mkdir()
    log = f"-Xlog:class+load=info:file={root}/load-%p.log"
    options = ("-Xint " if interpreted else "") + log
    with patch.dict(os.environ, {"JAVA_TOOL_OPTIONS": options}):
        ex.runtime.cache_clear()
        actual = ex.reference(ex.design(entries), root, jar, classes, workers=workers)
    expected = (jar if upstream else classes).as_uri().replace("file:///", "file:/")
    records = []
    for path in root.glob("load-*.log"):
        for line in path.read_text(encoding="utf-8").splitlines():
            if CLASS + " source:" in line:
                location = line.split(" source: ", 1)[1].rstrip("/")
                ex.check(location == expected, "Unexpected loaded class " + location)
                records.append("jar" if upstream else "compiled")
    ex.check(
        len(records) == math.ceil(len(entries) / 12), "Missing class load evidence"
    )
    batch = ex.pack_external(entries, actual, root)
    batch["class_loads"] = records
    host = batch["runtime"]
    ex.check(("interpreted mode" in host["jdk"]) == interpreted, "Wrong JVM mode")
    host["jdk"] = host["jdk"].removeprefix(
        "Picked up JAVA_TOOL_OPTIONS: " + options + " | "
    )
    host["javac"] = host["javac"].splitlines()[-1]
    return batch


def collect_jvm(root, jar, protocol, entries):
    classes = root / "original"
    info = compile_classes(classes, jar, protocol)
    cases = {}
    for key in IDS:
        entry = next(e for e in entries if e["id"] == key)
        # Aliases only change the output directories. The properties must match byte for byte.
        copies = [dict(entry, id=f"copy-{i}") for i in range(5)]
        cases[key] = {}
        for interpreted in (False, True):
            for layout in (SAME, FRESH):
                cell = ("xint" if interpreted else "normal") + "_" + layout
                groups = [copies] if layout == SAME else [[e] for e in copies]
                runs = []
                for i, group in enumerate(groups):
                    path = root / f"{key}-{cell}-{i}"
                    run = capture(
                        path,
                        jar,
                        classes,
                        group,
                        1,
                        interpreted=interpreted,
                        upstream=True,
                    )
                    for item in run["rows"]:
                        item["id"] = key
                    runs.append(run)
                cases[key][cell] = runs
                print(key, cell, flush=True)
    return dict(build=info, cases=cases)


def replay_case(args):
    entry, original, ref = args
    e = dict(entry, events=ref["events"])
    return matched((e, original, {"frozen": ref}))


def collect_caps(root, jar, protocol, entries, original, source, workers, landing):
    batches = {}
    with ProcessPoolExecutor(workers) as pool:
        for cap in LANDING_CAPS if landing else CAPS:
            classes = root / ("classes-" + cap)
            info = compile_classes(classes, jar, protocol, source, cap, landing)
            batch = capture(root / cap, jar, classes, entries, workers)
            batch["build"] = info
            batch["replay"] = list(
                pool.map(
                    replay_case, zip(entries, original, batch["rows"], strict=True)
                )
            )
            batches[cap] = batch
            print("Finished cap", cap, flush=True)
    return batches


def run(kind, path, jar, source, workers):
    ex.check(
        not path.exists() and ex.sha(jar) == ex.JAR_ID,
        "Use a new output path and the original JAR",
    )
    protocol, original, entries, _ = ex.inputs()
    meta = dict(
        metadata(),
        protocol=LANDING_PROTOCOL if kind == "landing" else PROTOCOL,
        kind=kind,
        code_sha256=ex.sha(Path(__file__)),
    )
    print(meta, flush=True)
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        if kind != "jvm":
            data = collect_caps(
                root,
                jar.resolve(),
                protocol,
                entries,
                original,
                source,
                workers,
                kind == "landing",
            )
        else:
            data = collect_jvm(root, jar.resolve(), protocol, entries)
    raw = dict(meta=meta, data=data)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(gzip.compress(canonical(dict(raw, sha256=digest(raw))), mtime=0))


def verify_run(run, entries, upstream=False):
    host = run["runtime"]
    ex.check(
        host["jar_sha256"] == ex.JAR_ID and host["openrocket"] == "23.09",
        "JAR identity",
    )
    expected = ["jar" if upstream else "compiled"] * math.ceil(len(entries) / 12)
    ex.check(run["class_loads"] == expected, "Incomplete class checks")
    for e, r in zip(entries, run["rows"], strict=True):
        ex.check(
            e["id"] == r["id"]
            and e["runtime"]["properties_sha256"] == r["properties_sha256"]
            and e["runtime"]["checks"] == r["checks"]
            and set(e["events"]) == set(r["events"])
            and r["events"]["RECOVERY_DEVICE_DEPLOYMENT"]
            <= r["state"]["time_s"]
            < r["events"]["GROUND_HIT"],
            "Changed case, input, events or deployment",
        )


def jvm_summary(data):
    protocol, _, entries, _ = ex.inputs()
    ex.check(
        data["build"] == {"helper_sha256": protocol["files"][ex.JAVA]}, "Changed helper"
    )
    ex.check(set(data["cases"]) == set(IDS), "Wrong repeat cohort")
    summary = {}
    for key in IDS:
        e = next(r for r in entries if r["id"] == key)
        cells = data["cases"][key]
        expected = {
            f"{vm}_{layout}" for vm in ("normal", "xint") for layout in (SAME, FRESH)
        }
        ex.check(set(cells) == expected, "Missing cell")
        out = summary[key] = {}
        for cell, runs in cells.items():
            shared = cell.endswith(SAME)
            ex.check(len(runs) == (1 if shared else 5), "Wrong number of JVMs")
            for run in runs:
                verify_run(run, [e] * (5 if shared else 1), upstream=True)
                ex.check(
                    ("interpreted mode" in run["runtime"]["jdk"])
                    == cell.startswith("xint"),
                    "JVM",
                )
            rows = [r for run in runs for r in run["rows"]]
            xy = [(r["reference"]["east_m"], r["reference"]["north_m"]) for r in rows]
            hit = [r["events"]["GROUND_HIT"] for r in rows]
            out[cell] = dict(
                deployment=len(
                    {r["events"]["RECOVERY_DEVICE_DEPLOYMENT"] for r in rows}
                ),
                state=len({digest(r["state"]) for r in rows}),
                logs=len({r["log_sha256"] for r in rows}),
                xy=len(set(xy)),
                landing=len(set(hit)),
                max_dt_s=max(hit) - min(hit),
                max_dx_m=max(math.dist(a, b) for a, b in combinations(xy, 2)),
            )
    return summary


def times(values):
    values = np.abs(values)
    ex.check(np.all(np.isfinite(values)), "Non-finite descent time")
    return dict(
        p95_s=float(np.percentile(values, 95)),
        max_s=float(max(values)),
        outside=int(sum(values >= 0.05)),
    )


def cap_summary(batches, landing=False):
    protocol, _, entries, _ = ex.inputs()
    local = ex.load(ex.DATA)[0]["local"]
    caps = LANDING_CAPS if landing else CAPS
    ex.check(set(batches) == set(caps), "Incomplete cap set")
    out = {}
    prior = None
    for cap in caps:
        batch = batches[cap]
        verify_run(batch, entries)
        info = batch["build"]
        ex.check(
            info["source_sha256"] == SOURCE
            and info.get("landing_only", False) == landing
            and info["cap_s"] == float(cap)
            and info["helper_sha256"] == protocol["files"][ex.JAVA]
            and len(info["class_sha256"]) == 64,
            "Wrong build",
        )
        replay = batch["replay"]
        errors = []
        for e, a, r, m in zip(entries, local, batch["rows"], replay, strict=True):
            ex.check(
                e["id"] == a["id"] == m["id"]
                and not m["early"]
                and m["start_s"] == r["state"]["time_s"]
                and m["or_land"] == r["events"]["GROUND_HIT"],
                "Unmatched replay",
            )
            errors.append(ex.errors(a, r, e["project"]["wind"]["direction_deg"]))
        base = batches[CAPS[0]]["rows"]
        records = list(zip(base, batch["rows"], strict=True))
        xy = [r["vector_pct"] for r in errors]
        row = dict(
            count=len(replay),
            changed_entry=sum(a["state"] != b["state"] for a, b in records),
            changed_event=sum(
                a["events"]["RECOVERY_DEVICE_DEPLOYMENT"]
                != b["events"]["RECOVERY_DEVICE_DEPLOYMENT"]
                for a, b in records
            ),
            full=times([r["descent_abs_s"] for r in errors]),
            xy_pct=np.percentile(xy, [95, 100]).tolist(),
        )
        for name in ("new", "old", "tight"):
            row[name] = times([r[name] - r["or_land"] for r in replay])
        row["new_tight"] = times([r["new"] - r["tight"] for r in replay])
        # Post hoc. Subtract the signed matched error row by row, before taking
        # absolute values. OR's landing time cancels exactly in this expression.
        row["entry_residual"] = times(
            [
                (a["t_land"] - a["t_dep"])
                - (m["new"] - r["events"]["RECOVERY_DEVICE_DEPLOYMENT"])
                for a, m, r in zip(local, replay, batch["rows"], strict=True)
            ]
        )
        if prior is not None:
            row["or_change_from_previous"] = times(
                [
                    b["events"]["GROUND_HIT"] - a["events"]["GROUND_HIT"]
                    for a, b in zip(prior, batch["rows"], strict=True)
                ]
            )
        prior = batch["rows"]
        for metric, keys in (
            ("entry_time_s", ("time_s",)),
            ("entry_m", ex.replay.FIELDS[:3]),
            ("entry_m_s", ex.replay.FIELDS[3:6]),
        ):
            row[metric] = max(
                math.dist([a["state"][k] for k in keys], [b["state"][k] for k in keys])
                for a, b in records
            )
        for label, tumble in (("without_tumble", False), ("tumble", True)):
            subset = [
                i for i, r in enumerate(base) if ("TUMBLE" in r["events"]) == tumble
            ]
            # Split the residual on each row into the event-to-entry lag
            # difference and the remaining descent under the same app clock.
            lag, remaining = [], []
            for i in subset:
                a, r, m = local[i], batch["rows"][i], replay[i]
                lag.append(
                    (a["entry"][0] - a["t_dep"])
                    - (m["start_s"] - r["events"]["RECOVERY_DEVICE_DEPLOYMENT"])
                )
                remaining.append(
                    (a["t_land"] - a["entry"][0]) - (m["new"] - m["start_s"])
                )
            row[label] = dict(
                count=len(subset),
                full=times([errors[i]["descent_abs_s"] for i in subset]),
                entry_lag=times(lag),
                remaining=times(remaining),
                entry_residual=times([a + b for a, b in zip(lag, remaining, strict=True)]),
                matched=times(
                    [replay[i]["new"] - replay[i]["or_land"] for i in subset]
                ),
            )
        out[cap] = row
    return out


def review(kind, path):
    raw = json.loads(gzip.decompress(path.read_bytes()))
    claimed = raw.pop("sha256")
    ex.check(
        digest(raw) == claimed
        and raw["meta"]["protocol"]
        == (LANDING_PROTOCOL if kind == "landing" else PROTOCOL)
        and raw["meta"]["kind"] == kind,
        "Changed archive or protocol",
    )
    if kind == "jvm":
        return jvm_summary(raw["data"])
    return cap_summary(raw["data"], kind == "landing")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("kind", choices=("caps", "jvm", "landing"))
    cli.add_argument("--jar", type=Path)
    cli.add_argument("--source", type=Path)
    cli.add_argument("--output", type=Path)
    cli.add_argument("--workers", type=int, default=3)
    args = cli.parse_args()
    path = args.output or DATA / (args.kind + ".json.gz")
    if args.jar:
        if args.kind != "jvm" and not args.source:
            cli.error("cap runs require --source AbstractEulerStepper.java")
        run(args.kind, path, args.jar, args.source, args.workers)
    print(json.dumps(review(args.kind, path), indent=2))
