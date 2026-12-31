"""H1: pair every native trajectory with the same platform's archived v4.1 result."""

import argparse
import hashlib
import json
import lzma
import os
from pathlib import Path

from tools.ci import continuous_grid as grid, v4_platforms as v4
from tools import v4_qualification as q

DIR = q.ROOT / "validation/release/v42"
GATES = json.loads((DIR / "gates.json").read_bytes())


def baseline(name, kind):
    folder = DIR / "baseline"
    raw = (folder / "manifest.json").read_bytes()
    q.require(
        hashlib.sha256(raw).hexdigest() == GATES["baseline_manifest_sha256"],
        "baseline manifest changed",
    )
    meta = json.loads(raw)
    q.require(meta["commit"] == GATES["baseline"], "wrong historical tag")
    filename = f"{name}-{kind}.xz"
    locked = meta["files"][filename]
    buf = (folder / filename).read_bytes()
    q.require(
        hashlib.sha256(buf).hexdigest() == locked["sha256"], "baseline archive changed"
    )
    data = lzma.decompress(buf)
    q.require(
        hashlib.sha256(data).hexdigest() == locked["raw_sha256"],
        "baseline stream changed",
    )
    if kind == "grid":
        return json.loads(data)["rows"]
    return [json.loads(x) for x in data.splitlines()[1:]]


def assess(previous, current, old_ext, new_ext):
    limits = GATES["H1"]
    maxima = dict.fromkeys(q.LIMITS, 0.0)
    failures = []

    def account(key, delta, flags):
        if not flags or any(not q.finite(v) or v > limits[k] for k, v in delta.items()):
            failures.append(key)
        for k, v in delta.items():
            if q.finite(v):
                maxima[k] = max(maxima[k], v)

    for a, b in zip(previous, current, strict=True):
        r = grid.fg.difference(a, b)
        account(
            ["grid", a["index"]],
            dict(
                landing_mm=r["horizontal_mm"],
                peak_mm=r["apogee_mm"],
                event_ms=r["event_ms"],
            ),
            r["landed"]
            and r["events"]
            and r["flags"]
            and r["decisions"]
            and a["solver_hash"] == b["solver_hash"],
        )
    for a, b in zip(old_ext, new_ext, strict=True):
        q.require(
            all(
                a[k] == b[k]
                for k in ("index", "family", "input_sha256", "reference_sha256")
            ),
            "changed extended input",
        )
        q.require(not a["errors"] and not b["errors"], "extended solver failure")
        for k in ("main", "reference") if "reference" in a else ("main",):
            x, y = (a, b) if k == "main" else (a[k], b[k])
            account([k, a["index"]], q.differences(x, y), x["status"] == y["status"])
    return dict(maximum=maxima, failures=failures, passed=not failures)


def compare(name, grid_path, extended, flags_dir, local=False):
    a = baseline(name, "grid")
    b = json.loads(grid_path.read_bytes())
    h, rows, _ = v4.read(extended)
    ref = baseline(name, "v4")
    n = GATES["H2"]
    q.require(
        len(a) == n["traditional"]
        and len(ref) == n["extended"]
        and sum("reference" in r for r in ref) == n["independent"],
        "wrong matrix",
    )
    q.require(
        h["version"] == GATES["version"] and b["commit"] == h["batch"]["commit"],
        "mixed source",
    )
    if not local:
        batch = q.batch_identity(ci=True)
        q.require(
            h["batch"] == batch
            and h["platform"] == name
            and (b["run"], b["attempt"]) == (batch["run"], batch["attempt"]),
            "mixed batch",
        )
    grid.fg.validate(b, name, indices=grid.CASES)
    for row in rows:
        q.require_compiled(row)
    report = assess(a, b["rows"], ref, rows)
    records = []
    for label, sha in [("base", GATES["baseline"]), ("candidate", b["commit"])]:
        obj = json.loads((flags_dir / (label + "-flags.json")).read_bytes())
        env = obj["environment"]
        q.require(
            (env["system"], env["arch"]) == q.PLATFORMS[name][:2], "wrong flag platform"
        )
        if not local:
            q.check_environment(env, name)
            q.require(
                (obj["run"], obj["attempt"]) == (batch["run"], str(batch["attempt"])),
                "mixed warning capture",
            )
        q.require(
            obj["commit"] == sha
            and q.digest(obj["rows"]) == obj["sha256"]
            and len(obj["rows"]) == len(rows),
            "invalid flag capture",
        )
        for x, y in zip(obj["rows"], rows, strict=True):
            q.require(
                x["index"] == y["index"] and x["input_sha256"] == y["input_sha256"],
                "wrong flag case",
            )
        records.append(obj["rows"])
    flips = [i for i, (x, y) in enumerate(zip(*records, strict=True)) if x != y]
    report.update(
        platform=name,
        batch=h["batch"],
        flag_changes=flips,
        traditional=len(a),
        extended=len(ref),
        passed=report["passed"] and len(flips) == GATES["H1"]["flips"],
    )
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--local", choices=q.PLATFORMS)
    args = parser.parse_args()
    root = args.evidence
    reports = []
    if args.local and os.getenv("GITHUB_ACTIONS") == "true":
        parser.error("local comparisons cannot qualify a release")
    for name in [args.local] if args.local else q.PLATFORMS:
        folder = root / ("v4-" + name)
        reports.append(
            compare(
                name,
                root / "grid" / (name + ".json"),
                folder / "qualification.jsonl",
                folder,
                bool(args.local),
            )
        )
    with args.output.open("x", encoding="utf8") as f:
        json.dump(reports, f, allow_nan=False, indent=2)
    print(reports)
    raise SystemExit(not all(r["passed"] for r in reports))
