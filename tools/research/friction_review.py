"""Pair accepted post-guard outputs with untouched Apple Silicon v2 records."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

from tools.ci import fixed_gust as gust, fixed_platform as frozen
from tools.research.mesh_shooting import INDICES, study
from tools.research.review21 import DATA, read, save, start
from tools.rules_dataset import digest


def capture(i):
    if i < 120:
        return frozen.generate(i)
    if i in gust.INDICES:
        return gust.capture(i, False)
    return study(i)


def previous():
    base = json.loads(frozen.LIVE_BASELINE.read_bytes())["rows"]
    with ZipFile(gust.ROOT / "native/grid-macOS-arm64.zip") as archive:
        arm = json.loads(archive.read("macOS-arm64.json"))
    wind = gust.validate(arm, "macOS-arm64")
    low = json.loads((gust.ROOT / "low_margin.json").read_bytes())
    if digest(low["rows"]) != low["rows_sha256"]:
        raise ValueError("Prior cohort changed")
    return base + wind + low["rows"]


def run(output, workers):
    meta = start()
    with ProcessPoolExecutor(workers) as pool:
        rows = list(pool.map(capture, [*range(120), *gust.INDICES, *INDICES]))
    baseline = previous()
    # Store the unchanged rows by hash, retaining full rows for any changes.
    records = []
    for a, b in zip(baseline, rows, strict=True):
        if a["index"] != b["index"]:
            raise ValueError("Unexpected row order")
        item = dict(index=a["index"], before=digest(a), after=digest(b))
        if a != b or item["before"] != item["after"]:
            item["row"] = b
        records.append(item)
    save(output, meta, records)


def native(
    folder=DATA / "native",
    run_id=50604190785,
    commit="b86fb56689e04ef4b2db49a3bdcddafee89837c6",
):
    """Require the same observations as v2 on each of the three hosts."""
    info = json.loads((folder / "manifest.json").read_bytes())
    if info["run_id"] != run_id or info["commit"] != commit:
        raise ValueError("Unexpected fixed-grid build")
    if len(info["jobs"]) != 4 or any(
        r["conclusion"] != "success" for r in info["jobs"]
    ):
        raise ValueError("Native workflow incomplete")
    expected = {"grid-" + p for p in (*gust.PLATFORMS, "report")}
    if {r["name"] for r in info["artifacts"]} != expected:
        raise ValueError("Missing an archive")
    for item in info["artifacts"]:
        path = folder / (item["name"] + ".zip")
        raw = path.read_bytes()
        if (
            len(raw) != item["size_in_bytes"]
            or "sha256:" + sha256(raw).hexdigest() != item["digest"]
        ):
            raise ValueError("Modified native ZIP")
        with ZipFile(path) as current, ZipFile(gust.ROOT / "native" / path.name) as old:
            if set(old.namelist()) != set(current.namelist()):
                raise ValueError("Different archive contents")
            for name in old.namelist():
                a, b = json.loads(old.read(name)), json.loads(current.read(name))
                if name in {k + ".json" for k in gust.PLATFORMS}:
                    a.update(commit=info["commit"], run=str(info["run_id"]))
                if digest(a) != digest(b):
                    raise ValueError(("Changed native output", name))
    return info["run_id"]


def analyze(records):
    rows = []
    baseline = previous()
    for a, item in zip(baseline, records, strict=True):
        b = item.get("row", a)
        if (
            a["index"] != item["index"]
            or digest(a) != item["before"]
            or digest(b) != item["after"]
        ):
            raise ValueError("Unpaired guard records")
        rows.append(b)
    return dict(
        total=len(rows),
        changed=[r["index"] for r in records if "row" in r],
        frozen_120=frozen.compare(baseline[:120], rows[:120])["maximum"],
        gust_300=gust.compare(baseline[120:420], rows[120:420]),
        low_margin_nodes={
            r["index"]: [f["friction_nodes"] for f in r["flights"][:3]]
            for r in rows[420:]
        },
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, default=DATA / "guard.json.gz")
    cli.add_argument("--workers", type=int, default=2)
    cli.add_argument("--run", action="store_true")
    args = cli.parse_args()
    if args.run:
        run(args.output, args.workers)
    print(analyze(read(args.output)))
    print("Native records match v2", native())
