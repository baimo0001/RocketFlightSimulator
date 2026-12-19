"""Perturb only OpenRocket's position at deployment, with a zero repeat."""

import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile

import numpy as np

from tools.rail_coefficients import JAR_ID
from tools.v2_entry_perturbation import perturbations, NORM
from tools.v2_invariants import fixture
from tools.validation_design import properties


def read(file):
    with file.open() as stream:
        return [list(map(float, row)) for row in list(csv.reader(stream))[1:]]


def probe(jar, root, indices):
    if hashlib.sha256(jar.read_bytes()).hexdigest() != JAR_ID:
        raise ValueError("Use the locked OpenRocket 23.09 JAR")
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
            "tools/OpenRocketReference.java",
        ],
        check=True,
    )
    cases = []
    for index in indices:
        p = fixture(index)
        text = properties(
            dict(project=p, drag_mode="matched" if p["body"]["drag_model"] == "constant" else "geometry")
        )
        for label, delta in [
            ("base", [0.0] * 3),
            ("repeat", [0.0] * 3),
            ("moved", perturbations(index)[0]),
        ]:
            case = root / f"{index}_{label}"
            case.mkdir()
            path = case / "input.properties"
            path.write_text(
                text + f"entry_control={index}\nentry_offset_m=" + ",".join(map(str, delta)) + "\n"
            )
            cases.append(f"{path}\t{case}\n")
    batch = root / "cases.txt"
    batch.write_text("".join(cases))
    subprocess.run(
        [
            "java",
            "-XX:TieredStopAtLevel=1",
            "-Xmx768m",
            "-Djava.awt.headless=true",
            "--add-opens=java.base/java.lang=ALL-UNNAMED",
            "-cp",
            os.pathsep.join(map(str, (root, jar))),
            "OpenRocketReference",
            "--batch",
            str(batch),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
    )
    rows = []
    for i in indices:
        a, repeat, b = (
            read(root / f"{i}_{label}" / "descent.csv") for label in ("base", "repeat", "moved")
        )
        shift = math.dist(a[0][2:], b[0][2:])
        if a != repeat or a[0][0] != b[0][0] or abs(shift - NORM) > 1e-11:
            raise ValueError(
                ("Entry control failed", i, shift, a[0], repeat[0], b[0], a[-1], repeat[-1])
            )
        if max(abs(a[-1][-1]), abs(b[-1][-1])) > 1.0e-5:
            raise ValueError(("No landing", i, a[-1], b[-1]))
        first = next((j for j, (x, y) in enumerate(zip(a, b, strict=False)) if x[1] != y[1]), None)
        rows.append(
            dict(
                index=i,
                entry_m=shift,
                steps=[len(a) - 1, len(b) - 1],
                first_dt=first,
                horizontal_m=math.dist(a[-1][2:4], b[-1][2:4]),
                time_s=abs(a[-1][0] - b[-1][0]),
            )
        )
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("jar", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--size", type=int, default=90)
    args = parser.parse_args()
    cases = [i for i in range(3, 1000, 10) if i % 17 and i % 23][: args.size]
    with tempfile.TemporaryDirectory() as temporary:
        rows = probe(args.jar.resolve(), Path(temporary), cases)
    distances = [r["horizontal_m"] for r in rows]
    summary = dict(
        n=len(rows),
        entry_norm_m=NORM,
        above_mm=sum(d > 0.001 for d in distances),
        p99_m=float(np.percentile(distances, 99)),
        max_m=max(distances),
        zero_repeats_exact=True,
    )
    print(summary)
    args.output.write_text(json.dumps(dict(summary=summary, rows=rows), allow_nan=False, indent=2))
