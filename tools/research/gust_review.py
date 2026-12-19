"""Reproduce native gust-descent comparisons from saved runner output, without simulating."""

import gzip
import hashlib
from itertools import combinations
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import numpy as np
from tools.ci.compatibility import INDICES
from tools.ci.gust_clock import collect
from tools.ci.paired_platforms import PLATFORMS
from tools.research.gust_feedback import summarize
from tools.research.review_platforms import verify
from tools.v2_parity import read
from tools.verify_diagnostics import native_ok, report

ROOT = Path("validation/development/gust_clock")


def local_checks(directory, arm):
    table = gzip.decompress((ROOT / "mixed.csv.gz").read_bytes())
    stats = json.loads((ROOT / "mixed-report.json").read_bytes())
    if not (
        stats["same_build_exact"]
        and stats["same_build_rows"] == 1000
        and not stats["unexplained"]
        and stats["first_sha256"] == stats["second_sha256"] == hashlib.sha256(table).hexdigest()
    ):
        raise ValueError("Mixed repeat mismatch")
    with ZipFile(ROOT.parent / "review/platforms/parity-macOS-arm64.zip") as z:
        (directory / "before.csv").write_bytes(z.read("invariants.csv"))
    (directory / "after.csv").write_bytes(table)
    before, after = read(directory / "before.csv"), read(directory / "after.csv")
    differences = [i for i, (x, y) in enumerate(zip(before, after, strict=True)) if x != y]
    if differences != INDICES[:90]:
        raise ValueError("Unexpected mixed-suite changes")
    for a, b in zip(before, after, strict=True):
        if any(
            a[k] != b[k]
            for k in ("index", "project_hash", "body_hash", "apogee_m", "order", "status")
        ):
            raise ValueError("Input, apogee or event mismatch")
    timed = json.loads((ROOT / "cost.json").read_bytes())["rows"]
    for r, duration in zip(arm[:90], timed, strict=True):
        outcome = after[r["index"]]
        if r["replay"]["new"] != [float(outcome[k]) for k in ("east_m", "north_m", "time_s")]:
            raise ValueError("Mixed and instrumented flights disagree")
        if duration["index"] != r["index"] or any(
            duration[k]["endpoint"] != r["replay"][k] for k in ("old", "new")
        ):
            raise ValueError("Timing and instrumented flights disagree")
    matrix = json.loads(gzip.decompress((ROOT / "matrix.json.gz").read_bytes()))
    stats = report(matrix, True)
    if not native_ok(stats):
        raise ValueError("Compiled vs Python regression")
    verify(stats, ROOT / "matrix.summary.json")


def audit():
    rows = json.loads(gzip.decompress((ROOT / "feedback.json.gz").read_bytes()))
    if [r["index"] for r in rows] != INDICES[:90]:
        raise ValueError("Changed perturbation cohort")
    verify(summarize(rows), ROOT / "feedback.summary.json")
    raw = {}
    with TemporaryDirectory() as tmp:
        for name in PLATFORMS:
            with ZipFile(ROOT / f"clock-{name}.zip") as z:
                content = z.read(name + ".json")
            (Path(tmp) / (name + ".json")).write_bytes(content)
            raw[name] = json.loads(content)["rows"]
            if [r["index"] for r in raw[name]] != INDICES:
                raise ValueError("Missing or changed native rows")
            for row in raw[name]:
                if row["replay"]["new"] != [*row["xy"], row["time_s"]]:
                    raise ValueError("Replayed endpoint does not match production")
        results = collect(Path(tmp))
        verify(results, ROOT / "report.json")
        local_checks(Path(tmp), raw["macOS-arm64"])
    if results["retrospective_exceedances"] or results["candidate_failures"]:
        raise ValueError("Compatibility gates not met")
    for a, b in combinations(PLATFORMS, 2):
        left, right = raw[a], raw[b]
        # Recompute endpoint differences from flight reports independently of the replay fields.
        pairs = list(zip(left, right, strict=True))
        d = [math.hypot(x["xy"][0] - y["xy"][0], x["xy"][1] - y["xy"][1]) for x, y in pairs]
        t = [abs(x["time_s"] - y["time_s"]) for x, y in pairs]
        h = [abs(x["apogee_m"] - y["apogee_m"]) for x, y in pairs]
        if not np.isfinite([d, t, h]).all():
            raise ValueError("Nonfinite differences")
        p = results["pairs"][a + "/" + b]
        for array, key in ((d, "horizontal_m"), (t, "time_s")):
            if max(array) != p["controls"]["new"][key]["maximum"]:
                raise ValueError("Inconsistent maximum")
        print(a, b, "max horizontal mm, time ms, apogee mm", *(1000 * max(v) for v in (d, t, h)))
        print("worst indices", *(INDICES[int(np.argmax(v))] for v in (d, t, h)))
    return results


if __name__ == "__main__":
    audit()
