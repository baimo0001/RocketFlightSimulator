"""Observe or replay OpenRocket landing steps in alternating runs of identical inputs."""

import argparse
import gzip
from itertools import combinations
import json
import math
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from tools.research import or_controls as controls
from tools.research.or_controls import CLASS, DATA, IDS, SOURCE, ex
from tools.rules_dataset import canonical, digest

PROTOCOL = "5b2be38049c874ee36bf70c141bc31b8cde4c8e3"
DECLARATIONS = """
    private static int runNumber;
    private static final java.util.List<Double> clock = new java.util.ArrayList<>();
    private int runIndex;
    private int stepIndex;
"""
INITIALIZE = """
        if (this instanceof BasicLandingStepper) {
            runIndex = ++runNumber;
            stepIndex = 0;
        }
"""
REUSE = """
        if (this instanceof BasicLandingStepper) {
            double candidate = timeStep;
            if (runIndex == 1) clock.add(candidate);
            if (runIndex % 2 == 0) timeStep = clock.get(stepIndex);
            System.err.println("CLOCK " + runIndex + " " + stepIndex + " "
                    + status.getSimulationTime() + " " + candidate + " " + timeStep);
            stepIndex++;
        }
"""


def build(classes, jar, source, protocol):
    ex.check(ex.sha(source) == SOURCE, "Unexpected upstream source")
    info = controls.compile_classes(classes, jar, protocol)
    text = source.read_text(encoding="utf-8")
    for anchor, insertion in (
        ("protected double cd;", DECLARATIONS),
        ("this.cd = computeCD(status);", INITIALIZE),
        ("timeStep = Math.max(timeStep, MIN_TIME_STEP);", REUSE),
    ):
        ex.check(text.count(anchor) == 1, "Changed upstream implementation")
        text = text.replace(anchor, anchor + insertion)
    patched = classes / "AbstractEulerStepper.java"
    patched.write_bytes(text.encode())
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
            classes,
            patched,
        ],
        check=True,
    )
    return dict(
        info,
        source_sha256=SOURCE,
        patched_sha256=ex.sha(patched),
        class_sha256=ex.sha(classes / (CLASS.replace(".", "/") + ".class")),
    )


def trace(path):
    traces = [[] for _ in range(10)]
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("CLOCK "):
            continue
        _, run, step, t, candidate, chosen = line.split()
        row = int(run) - 1
        ex.check(0 <= row < 10 and len(traces[row]) == int(step), "Broken step order")
        traces[row].append([float(t), float(candidate), float(chosen)])
    return traces


def experiment(root, jar, source):
    ex.check(ex.sha(jar) == ex.JAR_ID, "Unexpected OR JAR")
    protocol, _, entries, _ = ex.inputs()
    classes = root / "classes"
    info = build(classes, jar, source, protocol)
    groups = {}
    for key in IDS:
        entry = next(e for e in entries if e["id"] == key)
        groups[key] = {}
        for mode in ("normal", "xint"):
            path = root / (key + "-" + mode)
            copies = [dict(entry, id=f"repeat-{i}") for i in range(10)]
            batch = controls.capture(
                path, jar, classes, copies, 1, interpreted=mode == "xint"
            )
            for row in batch["rows"]:
                row["id"] = key
            batch["steps"] = trace(path / "0.log")
            groups[key][mode] = batch
            print(key, mode, [len(r) for r in batch["steps"]], flush=True)
    return dict(
        protocol=PROTOCOL,
        script_sha256=ex.sha(Path(__file__)),
        build=info,
        groups=groups,
    )


def spread(rows):
    def max_distance(vectors):
        return max(math.dist(x, y) for x, y in combinations(vectors, 2))

    def entry(keys):
        return max_distance([[r["state"][k] for k in keys] for r in rows])

    times = [r["events"]["GROUND_HIT"] for r in rows]
    return dict(
        entry_m=entry(ex.replay.FIELDS[:3]),
        entry_m_s=entry(ex.replay.FIELDS[3:6]),
        landing_m=max_distance(
            [(r["reference"]["east_m"], r["reference"]["north_m"]) for r in rows]
        ),
        landing_s=max(times) - min(times),
    )


def compare(batch):
    rows, traces = batch["rows"], batch["steps"]
    ex.check(len(rows) == len(traces) == 10 and all(traces), "Missing clock evidence")
    ex.check(len({r["state"]["time_s"] for r in rows}) == 1, "Different initial time")
    baseline = [step[1] for step in traces[0]]
    changed = 0
    for i, (row, steps) in enumerate(zip(rows, traces, strict=True)):
        t = row["state"]["time_s"]
        if i % 2:
            ex.check(len(steps) == len(baseline), "Partial replay")
        for k, (start, proposed, used) in enumerate(steps):
            target = baseline[k] if i % 2 else proposed
            ex.check(
                start == t and used == target and 0.001 <= proposed <= 0.5, "Wrong step"
            )
            changed += used != proposed
            t = start + used
        hit = row["events"]["GROUND_HIT"]
        ex.check(steps[-1][0] < hit <= t, "Unexpected landing interval")
    free = traces[::2]
    # Compare the same step number, up to the last step common to all five runs.
    spans = [
        max(s[1] for s in group) - min(s[1] for s in group)
        for group in zip(*free, strict=False)
    ]

    def first(threshold):
        for k, diff in enumerate(spans):
            if diff > threshold:
                return dict(index=k, start_s=free[0][k][0], range_s=diff)
        return None

    return dict(
        free=spread(rows[::2]),
        held=spread(rows[1::2]),
        replaced=changed,
        first=first(0),
        over_ms=first(0.001),
    )


def analyze(data):
    protocol, _, entries, _ = ex.inputs()
    info = data["build"]
    ex.check(
        data["protocol"] == PROTOCOL
        and info["source_sha256"] == SOURCE
        and info["helper_sha256"] == protocol["files"][ex.JAVA]
        and len(info["patched_sha256"]) == len(info["class_sha256"]) == 64
        and set(data["groups"]) == set(IDS),
        "Unverified upstream, cohort or protocol",
    )
    summary = {}
    for key, modes in data["groups"].items():
        ex.check(set(modes) == {"normal", "xint"}, "Missing mode")
        entry = next(e for e in entries if e["id"] == key)
        summary[key] = {}
        for mode, batch in modes.items():
            controls.verify_run(batch, [entry] * 10)
            ex.check(
                ("interpreted mode" in batch["runtime"]["jdk"]) == (mode == "xint"),
                "JVM",
            )
            summary[key][mode] = compare(batch)
    return summary


def load(path):
    data = json.loads(gzip.decompress(path.read_bytes()))
    fingerprint = data.pop("sha256")
    ex.check(digest(data) == fingerprint, "Changed feedback archive")
    return data


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, default=DATA / "feedback.json.gz")
    cli.add_argument("--jar", type=Path)
    cli.add_argument("--source", type=Path)
    args = cli.parse_args()
    if args.jar:
        if not args.source or args.output.exists():
            cli.error("Use --source and a new --output file")
        with TemporaryDirectory() as folder:
            raw = experiment(Path(folder).resolve(), args.jar.resolve(), args.source)
        with args.output.open("xb") as out:
            out.write(gzip.compress(canonical(dict(raw, sha256=digest(raw))), mtime=0))
    print(json.dumps(analyze(load(args.output)), indent=2))
