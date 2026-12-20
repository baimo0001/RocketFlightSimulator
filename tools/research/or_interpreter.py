"""Repeat the original Java batches twice with interpreted execution."""

import argparse
import math
import os
from pathlib import Path
from unittest.mock import patch

import numpy as np

from tools.research import gust_external as external
from tools.rules_dataset import digest
from tools.research.review21 import DATA, read, save, start


def run(jar, output, workers):
    meta = start()
    protocol, _, entries, _ = external.inputs()
    with patch.dict(os.environ, {"JAVA_TOOL_OPTIONS": "-Xint"}):
        rows = external.run_external(jar.resolve(), entries, protocol, workers)
    for batch in rows.values():
        if (
            "-Xint" not in batch["runtime"]["jdk"]
            or "interpreted mode" not in batch["runtime"]["jdk"]
        ):
            raise ValueError("Unverified JVM execution mode")
    save(output, dict(meta, workers=workers, options="-Xint"), rows)


def analyze(batches):
    _, original, entries, snapshot = external.inputs()
    cases = list(external.pairs(entries, original, snapshot, batches))
    for batch in batches.values():
        version = batch["runtime"]["jdk"]
        if "-Xint" not in version or "interpreted mode" not in version:
            raise ValueError("Missing interpreter record")
    drift = external.repeat_drift(batches)
    pairs = [(r["repeat_1"], r["repeat_2"]) for _, _, r in cases]
    # Canonical decimal tokens preserve signed zero and round-trip binary64.
    # Hashing the deployment log separately checks the original file bytes.
    for key in ("events", "state", "reference", "log_sha256"):
        drift["changed_" + key] = sum(
            digest(a[key]) != digest(b[key]) for a, b in pairs
        )
    drift["changed_rows"] = sum(digest(a) != digest(b) for a, b in pairs)
    xy = [
        math.dist(
            [a["reference"][k] for k in ("east_m", "north_m")],
            [b["reference"][k] for k in ("east_m", "north_m")],
        )
        for a, b in pairs
    ]
    drift["p95_m"] = float(np.percentile(xy, 95))
    drift["above_mm"] = sum(x > 0.001 for x in xy)
    drift["worst"] = pairs[int(np.argmax(xy))][0]["id"]
    drift["changed_xy_same_state"] = sum(
        x > 0 and a["state"] == b["state"] for x, (a, b) in zip(xy, pairs, strict=True)
    )
    for key in ("RECOVERY_DEVICE_DEPLOYMENT", "GROUND_HIT"):
        drift[key] = sum(a["events"][key] != b["events"][key] for a, b in pairs)
    drift["cases"] = len(pairs)
    return drift


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--jar", type=Path)
    cli.add_argument("--output", type=Path, default=DATA / "xint.json.gz")
    cli.add_argument("--workers", type=int, default=4)
    args = cli.parse_args()
    if args.jar:
        run(args.jar, args.output, args.workers)
    print(analyze(read(args.output)))
