"""Recheck a full local six-DOF run and optionally compare a second local runtime.

No Actions identity is created or accepted. Run with the recorded numerical
sources on PYTHONPATH so the complete solver and input fingerprints can be checked.
"""

import argparse
from collections import Counter
import json
from pathlib import Path

from rocket import __version__
from tools import v4_qualification as q
from tools.ci import v4_platforms as platforms


def review(path, inputs, files):
    meta, rows, sha = platforms.read(path)
    q.require(meta["batch"]["ci"] is False and meta["platform"] is None, "Requires a local run")
    q.require(meta["protocol"] == q.PROTOCOL and meta["version"] == __version__, "Protocol changed")
    q.require(meta["files"] == files and meta["source"] == q.digest(files), "Different sources")
    q.require(meta["inputs_sha256"] == q.digest(inputs), "Different inputs")
    q.require(meta["count"] == len(rows) == len(inputs) == 1000, "Incomplete batch")
    pairs = []
    n = ref = 0
    for i, (row, case) in enumerate(zip(rows, inputs, strict=True)):
        delta = platforms.check_row(row, case, q.project(i))
        q.require_compiled(row)
        n += len(row["sections"])
        if delta is not None:
            ref += len(row["reference"]["sections"])
            pairs.append((i, delta))
    q.require(meta["comparisons"] == len(pairs) == 100, "Missing independent repeats")
    group_counts = Counter(rows[i]["family"] for i, _ in pairs)
    q.require(group_counts == Counter({name: 10 for name in q.FAMILIES}), "Unbalanced subset")
    summary = platforms._summary(pairs)
    q.require(not summary["failures"], "Numerical tolerance exceeded")
    return dict(
        ci=False,
        batch=meta["batch"], source=meta["source"], protocol=meta["protocol"],
        sha256=sha, rows_sha256=meta["rows_sha256"], inputs_sha256=meta["inputs_sha256"],
        environment=meta["environment"], workers=meta["workers"],
        families=Counter(r["family"] for r in rows), count=len(rows), native_tracks=n,
        native_reference_tracks=ref, limits=q.LIMITS, cross_solver=summary,
    ), rows


def compare(x, y):
    pairs = [(i, q.differences(a, b)) for i, (a, b) in enumerate(zip(x, y, strict=True))]
    repeats = [(i, q.differences(a["reference"], y[i]["reference"]))
               for i, a in enumerate(x) if "reference" in a]
    return dict(identical_rows=sum(q.encode(a) == q.encode(b) for a, b in zip(x, y, strict=True)),
                LSODA=platforms._summary(pairs), DOP853=platforms._summary(repeats))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--second", type=Path)
    args = parser.parse_args()
    inputs, files = q.expected_inputs(q.COUNT), q.source_manifest()
    first, rows = review(args.run, inputs, files)
    result = {"primary": first}
    if args.second:
        result["second"], other = review(args.second, inputs, files)
        result["between"] = compare(rows, other)
    print(json.dumps(result, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
