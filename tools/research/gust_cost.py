"""Alternate the two adaptive descent clocks on the unmodified 90 mixed projects."""

import argparse
import json
from pathlib import Path
from statistics import median
from time import perf_counter
from unittest.mock import patch

from rocket import recovery23
from tools.ci.compatibility import capture, INDICES


def timed(index, old_clock):
    descent = recovery23.descent

    def method(rhs, start, end, state, names, check, **options):
        if old_clock:
            options = {}
        return descent(rhs, start, end, state, names, check, **options)

    with patch.object(recovery23, "descent", method):
        start = perf_counter()
        row = capture(index)
        elapsed = perf_counter() - start
    return dict(elapsed_s=elapsed, endpoint=[*row["xy"], row["time_s"]])


def measure():
    for old in (True, False):
        timed(INDICES[0], old)
    rows = []
    for j, i in enumerate(INDICES[:90]):
        order = ("new", "old") if j % 2 else ("old", "new")
        run = dict(index=i, first=order[0])
        for k in order:
            run[k] = timed(i, k == "old")
        rows.append(run)
    times = {k: median(r[k]["elapsed_s"] for r in rows) for k in ("old", "new")}
    ratio = median(r["new"]["elapsed_s"] / r["old"]["elapsed_s"] for r in rows)
    return dict(median_s=times, median_paired_ratio=ratio, rows=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = measure()
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(result["median_s"], result["median_paired_ratio"])
