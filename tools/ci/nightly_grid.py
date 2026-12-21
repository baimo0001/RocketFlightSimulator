"""One date-indexed, frozen reference shared by all three native fixed-grid jobs."""

import argparse
from datetime import date, datetime, timedelta, timezone
import hashlib
from itertools import combinations
import json
import os
from pathlib import Path

from tools.ci import fixed_gust as fg
from tools.rules_dataset import digest

EPOCH = date(2026, 12, 21)
SIZE, NIGHTS = 1000, 14
ARM = "macOS-arm64"
PAIRS = (*fg.PLATFORMS, *("/".join(x) for x in combinations(fg.PLATFORMS, 2)))


def indices(day):
    offset = (date.fromisoformat(day) - EPOCH).days
    if offset < 0 or date.fromisoformat(day).isoformat() != day:
        raise ValueError("Invalid UTC date")
    start = 1_000_000 + offset * SIZE
    return range(start, start + SIZE)


def fingerprint():
    # Normalize line endings across Windows and macOS. Restrict inputs to tracked
    # sources so generated native extensions and build products never contribute.
    files = [
        Path(s)
        for s in (
            "docs/V3_PROTOCOL.md",
            "requirements.txt",
            "tools/build_native.py",
            "tools/v2_invariants.py",
            "tools/verify_diagnostics.py",
            "tools/ci/fixed_gust.py",
            "tools/ci/nightly_grid.py",
        )
    ]
    files += sorted(
        p for p in Path("rocket").glob("*") if p.suffix in {".py", ".pyx", ".pxi"}
    )
    return digest(
        {
            p.as_posix(): hashlib.sha256(
                p.read_bytes().replace(b"\r\n", b"\n")
            ).hexdigest()
            for p in files
        }
    )


def context(day):
    return dict(
        day=day,
        source=fingerprint(),
        event=os.getenv("GITHUB_EVENT_NAME", "local"),
        attempt=int(os.getenv("GITHUB_RUN_ATTEMPT", "1")),
    )


def validate(data, platform, meta, *, reference=False):
    if data["nightly"] != meta:
        raise ValueError("Different date, code or attempt")
    return fg.validate(data, platform, reference, indices=indices(meta["day"]))


def read(path):
    return json.loads(path.read_bytes())


def compare(ref, candidates, *, complete=True):
    if complete and set(candidates) != set(fg.PLATFORMS):
        raise ValueError("Three distinct native platforms required")
    meta = ref["nightly"]
    batch = indices(meta["day"])
    reference = validate(ref, ARM, meta, reference=True)
    rows, comparisons = {}, {}
    for name in fg.PLATFORMS:
        if name not in candidates:
            continue
        data = candidates[name]
        if any(data[k] != ref[k] for k in ("commit", "run", "numpy", "scipy")):
            raise ValueError("Mixed builds or runs")
        if data["reference_sha256"] != ref["rows_sha256"]:
            raise ValueError("Different frozen reference")
        rows[name] = validate(data, name, meta)
        comparisons[name] = fg.compare(reference, rows[name], indices=batch)
    for a, b in combinations(rows, 2):
        comparisons[a + "/" + b] = fg.compare(rows[a], rows[b], indices=batch)
    if not comparisons:
        raise ValueError("Missing platform")
    report = dict(
        **meta,
        run=ref["run"],
        commit=ref["commit"],
        first=batch.start,
        reference=ref["rows_sha256"],
        geometries=[r["body_hash"] for r in reference],
        candidates={k: v["rows_sha256"] for k, v in candidates.items()},
        comparisons=comparisons,
        clean=complete and all(not t["failures"] for t in comparisons.values()),
    )
    return dict(report, sha256=digest(report))


def streak(reports, through, source):
    """Count a suffix only. Never treat manual runs, missing days or retries as new nights."""
    calendar = {}
    for doc in reports:
        item = dict(doc)
        if item.pop("sha256") != digest(item):
            raise ValueError("Damaged nightly report")
        if item["event"] == "schedule":
            calendar.setdefault(item["day"], []).append(item)
    runs, bodies = set(), set()
    last = date.fromisoformat(through)
    for offset in range(NIGHTS):
        day = (last - timedelta(days=offset)).isoformat()
        items = calendar.get(day, [])
        if len(items) != 1:
            break
        r = items[0]
        metrics = r["comparisons"]
        hashes = set(r["geometries"])
        if (
            not r["clean"]
            or not r["run"]
            or r["run"] in runs
            or r["attempt"] != 1
            or r["first"] != indices(day).start
            or r["source"] != source
            or len(hashes) != SIZE
            or len(r["geometries"]) != SIZE
            or bodies & hashes
            or set(r["candidates"]) != set(fg.PLATFORMS)
            or set(metrics) != set(PAIRS)
            or any(m["n"] != SIZE or m["failures"] for m in metrics.values())
        ):
            break
        bodies.update(hashes)
        runs.add(r["run"])
    ready = len(runs) == NIGHTS
    return dict(
        through=through,
        clean_nights=len(runs),
        unique_cases=len(bodies),
        eligible_for_review=ready,
        iid_upper95=1 - 0.05 ** (1 / len(bodies)) if ready else None,
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("freeze", "candidate", "compare", "streak"))
    cli.add_argument("folder", type=Path)
    cli.add_argument("--day", default=datetime.now(timezone.utc).date().isoformat())
    cli.add_argument("--platform", choices=fg.PLATFORMS)
    cli.add_argument("--workers", type=int, default=3)
    args = cli.parse_args()
    folder = args.folder
    if args.action == "streak":
        result = streak(
            (read(path) for path in folder.rglob("night.json")), args.day, fingerprint()
        )
        print(json.dumps(result, indent=2))
        return
    path = folder / "reference.json"
    if args.action == "freeze":
        meta = context(args.day)
        ref = fg.generate(
            path, args.workers, True, indices=indices(args.day), context=meta
        )
        validate(ref, ARM, meta, reference=True)
        return
    ref = read(path)
    meta = context(ref["nightly"]["day"])
    if ref["nightly"] != meta:
        raise ValueError("Reference build mismatch")
    if os.getenv("GITHUB_ACTIONS") == "true" and (
        ref["commit"] != os.environ["GITHUB_SHA"]
        or ref["run"] != os.environ["GITHUB_RUN_ID"]
    ):
        raise ValueError("Not from this run")
    if args.action == "candidate":
        if not args.platform:
            cli.error("--platform is required")
        validate(ref, ARM, meta, reference=True)
        path = folder / (args.platform + ".json")
        data = fg.generate(
            path, args.workers, indices=indices(meta["day"]), context=meta
        )
        data["reference_sha256"] = ref["rows_sha256"]
        fg.write(path, data)
        result = compare(ref, {args.platform: data}, complete=False)
        target = folder / (args.platform + ".summary.json")
    else:
        result = compare(ref, {k: read(folder / (k + ".json")) for k in fg.PLATFORMS})
        target = folder / "night.json"
    fg.write(target, result)
    print(json.dumps(result["comparisons"], indent=2))
    if any(r["failures"] for r in result["comparisons"].values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
