"""Repeat the frozen landing-only 1 ms experiment, retaining extra pre-deployment states."""

import argparse
import csv
import gzip
import json
from pathlib import Path
import subprocess

import numpy as np
from tools.v2_recovery_replay import FIELDS

from tools.research.deployment_substitution import cases
from tools.research.or_controls import capture, compile_classes, ex


def run(root, jar, source):
    protocol, _, entries, _ = ex.inputs()
    ex.check(ex.sha(jar) == ex.JAR_ID, "Expected OpenRocket 23.09")
    root.mkdir(parents=True)
    classes = root / "compiled"
    build = compile_classes(classes, jar, protocol, source, "0.001", True)
    helper = classes / "OpenRocketReference.java"
    # The helper already captured all states. Adjust the CSV filter after sim.simulate().
    old = "row[0]>railTraceEnd && !eventTimes.contains(row[0])"
    new = "row[0]>railTraceEnd && !eventTimes.contains(row[0]) && !extraRows.contains(row[0])"
    key = "Set<Double> eventTimes=new HashSet<>();"
    extra = """
        Set<Double> extraRows=new HashSet<>();
        for(FlightEvent ev:branch.getEvents()) {
            String kind=ev.getType().name();
            if(kind.equals("LAUNCHROD") || kind.equals("APOGEE") || kind.equals("BURNOUT"))
                extraRows.addAll(states.subMap(ev.getTime()-(kind.equals("APOGEE")?0.15:0.01),true,
                                               ev.getTime()+0.004,true).keySet());
        }
    """
    text = helper.read_text()
    ex.check(text.count(old) == text.count(key) == 1, "Unexpected observer")
    helper.write_text(text.replace(old, new).replace(key, key + extra))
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
            helper,
        ],
        check=True,
    )
    build["observer_sha256"] = ex.sha(helper)
    folder = root / "batch"
    batch = capture(folder, jar, classes, entries, 4)
    batch["build"] = build
    archive(root, batch)


def archive(root, batch):
    folder = root / "batch"
    ids = {u["id"] for group, u, *_ in cases() if not any(group)}
    records = []
    for r in batch["rows"]:
        if r["id"] not in ids:
            continue
        samples = folder / r["id"] / "states.csv"
        with samples.open() as f:
            a = np.array(
                [
                    [float(row[k]) for k in ("time_s", *FIELDS)]
                    for row in csv.DictReader(f)
                ]
            )
        events = r["events"]
        # Keep neighboring samples at each crossing and at the event timestamps.
        ii = [
            np.searchsorted(a[:, 0], events[name])
            for name in ("LAUNCHROD", "BURNOUT", "APOGEE")
        ]
        ii.append(int(np.argmax(a[:, 3])))
        ii.append(
            int(
                np.flatnonzero(
                    np.linalg.norm(a[:, 1:4], axis=1)
                    >= r["reference"]["effective_rail_m"]
                )[0]
            )
        )
        selected = sorted(
            {i + j for i in ii for j in range(-3, 4) if 0 <= i + j < len(a)}
        )
        r["samples"] = a[selected].tolist()
        r["samples_sha256"] = ex.sha(samples)
        records.append(r)
    batch["rows"] = records
    ex.check(len(records) == 31, "Missing observations")
    (root / "ascent.json.gz").write_bytes(
        gzip.compress(json.dumps(batch, separators=(",", ":")).encode(), mtime=0)
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("root", "jar", "source"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    run(args.root.resolve(), args.jar.resolve(), args.source.resolve())
