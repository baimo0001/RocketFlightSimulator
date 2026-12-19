"""Compare every platform pair, retaining a separate gusty compatibility envelope."""

import argparse
import hashlib
from itertools import combinations
import json
import math
from pathlib import Path

import numpy as np
from tools.v2_parity import read
from tools.v2_revised_checks import revised, common
from tools.v2_mixed_check import allowed

PLATFORMS = ("Windows-x64", "macOS-arm64", "macOS-x86_64")
BASELINE = Path("validation/development/paired_v2.json")


def paired(left, right):
    result = revised(common(left), common(right))
    bad = [v for v in result["violations"] if not allowed(v)]
    if bad:
        raise ValueError(("Unexpected event, status, input, apogee or endpoint change", bad))
    distances = []
    times = []
    for i, (a, b) in enumerate(zip(left, right, strict=True)):
        if allowed((i, "horizontal_m")):
            if (
                a["physics"] != "openrocket23"
                or a["status"] != "landed"
                or "deployment" not in a["order"]
            ):
                raise ValueError(("Missing deployed comparison", i))
            distances.append(math.hypot(*(float(a[k]) - float(b[k]) for k in ("east_m", "north_m"))))
            times.append(abs(float(a["time_s"]) - float(b["time_s"])))
    if len(distances) != 90:
        raise ValueError("Need all 90 compatibility gust descents")
    return dict(
        p99_m=float(np.percentile(distances, 99)),
        max_m=max(distances),
        p99_s=float(np.percentile(times, 99)),
        max_s=max(times),
    )


def report(folder):
    records = {}
    hashes = {}
    for name in PLATFORMS:
        root = folder / ("parity-" + name)
        records[name] = []
        for table in ("standard", "invariants"):
            path = root / (table + ".csv")
            rows = read(path)
            repeat = read(root / ("standard_repeat.csv" if table == "standard" else "repeat.csv"))
            if rows != repeat or len(rows) != 1000:
                raise ValueError(("Inexact repeat", name, table))
            hashes[name + "/" + table] = hashlib.sha256(path.read_bytes()).hexdigest()
            records[name].append(rows)
    pairs = {}
    for a, b in combinations(PLATFORMS, 2):
        standard = revised(common(records[a][0]), common(records[b][0]))
        if not standard["revised_pass"]:
            raise ValueError((a, b, standard["violations"]))
        pairs[a + "/" + b] = dict(
            standard=standard["maximum"], compatibility=paired(records[a][1], records[b][1])
        )
    return dict(files=hashes, pairs=pairs)


def check(result, baseline):
    # Retrospective, pooled upper envelope of v2.0.0 plus 1 mm or 1 ms.
    maxima = {
        k: max(pair["compatibility"][k] for pair in baseline["pairs"].values())
        for k in ("p99_m", "max_m", "p99_s", "max_s")
    }
    return [
        (name, k, v)
        for name, pair in result["pairs"].items()
        for k, v in pair["compatibility"].items()
        if v > maxima[k] + 0.001
    ]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    data = report(args.folder)
    data["retrospective_exceedances"] = check(data, json.loads(BASELINE.read_text()))
    print(data["pairs"])
    args.output.write_text(json.dumps(data, indent=2, allow_nan=False))
    if data["retrospective_exceedances"]:
        raise SystemExit(1)
