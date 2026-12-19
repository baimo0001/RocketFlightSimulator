"""Compare recorded decisions for identical compatibility descent inputs."""

import argparse
from collections import Counter
import gzip
import json
import math
from pathlib import Path
import platform

import numpy as np

from rocket.recovery23 import descent
from tools.v2_invariants import fixture
from tools.v2_step_trace import model
from tools.rules_dataset import digest


def capture(path):
    with gzip.open(path, "rt") as stream:
        original = json.load(stream)
    rows = {}
    for key, steps in original.items():
        index = int(key)
        t, *entry = steps[0][:7]
        dynamics, end = model(dict(index=index, project_hash=digest(fixture(index)), entry=[t] + entry))
        y = np.array([*entry, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0])
        trace = []
        sol = descent(dynamics.evaluate, t, end, y, ["landing"], lambda: None, trace=trace)
        if not sol.t_events[0]:
            raise ValueError("Incomplete descent")
        rows[key] = dict(entry=[t] + entry, trace=trace, xy=sol.y[:2, -1].tolist())
    return dict(arch=platform.machine(), rows=rows)


def compare(a, b):
    if a["rows"].keys() != b["rows"].keys():
        raise ValueError("Mismatched cohorts")
    rows = []
    for key, x in a["rows"].items():
        y = b["rows"][key]
        if x["entry"] != y["entry"]:
            raise ValueError("Mismatched entry")
        first = None
        for j, (s, t) in enumerate(zip(x["trace"], y["trace"], strict=False)):
            if s["dt_s"] != t["dt_s"]:
                first = dict(index=j, branches=s["branch"] + "/" + t["branch"], left=s, right=t)
                break
        if first is None and len(x["trace"]) != len(y["trace"]):
            raise ValueError("Missing clock divergence")
        rows.append(dict(index=int(key), first=first, horizontal_m=math.dist(x["xy"], y["xy"])))
    return dict(
        architectures=[a["arch"], b["arch"]],
        count=len(rows),
        branches=Counter(r["first"]["branches"] if r["first"] else "equal" for r in rows),
        max_m=max(r["horizontal_m"] for r in rows),
        rows=rows,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--compare", type=Path)
    args = parser.parse_args()
    if args.compare:
        with gzip.open(args.source, "rt") as a, gzip.open(args.compare, "rt") as b:
            data = compare(json.load(a), json.load(b))
        print({k: v for k, v in data.items() if k != "rows"})
        args.output.write_text(json.dumps(data, indent=2))
    else:
        with gzip.open(args.output, "wt") as stream:
            json.dump(capture(args.source), stream, allow_nan=False)
