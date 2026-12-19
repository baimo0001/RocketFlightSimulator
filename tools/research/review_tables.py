"""Recompute descriptive review tables from retained observations without solving flights."""

import argparse
from collections import Counter
import gzip
import json
from pathlib import Path
from statistics import median

import numpy as np

from tools.research.descent_refinement import summarize as descent_summary
from tools.research.exposure_check import summarize as exposures
from tools.research.review_platforms import matches, verify
from tools.research.sampling_curve import FIRST, summarize, uncertainty
from tools.verify_diagnostics import native_ok, report
from tools.verify_mesh import summary as mesh_summary

ROOT = Path("validation/development")
REVIEW = ROOT / "review"
LABELS = ("release", "reference", "fast", "elapsed")
ENGINE = ("release", "lsoda", "fixed")
MARKERS = (
    "edit",
    "debounce_end",
    "submit",
    "worker_start",
    "compute_done",
    "returned",
    "apply",
    "applied",
    "prepare",
    "prepared",
    "render",
    "render_done",
    "curve",
    "sensitivity",
)


def load(path):
    payload = path.read_bytes()
    return json.loads(gzip.decompress(payload) if path.suffix == ".gz" else payload)


def historical():
    runs = load(ROOT / "measurements.json")["sampling"]
    left, right = [runs[name]["rows"] for name in ("fixed", "lsoda")]
    deltas = []
    for a, b in zip(left, right, strict=True):
        if any(a[k] != b[k] for k in ("sampling", "seed", "n", "valid")):
            raise ValueError("Unmatched historical rows")
        deltas.append(a["area_m2"] - b["area_m2"])
    results = {}
    for label, run in runs.items():
        x, y = [
            np.array([r["area_m2"] for r in run["rows"] if r["sampling"] == m])
            for m in ("sobol", "random")
        ]
        if len(x) != 20 or len(y) != 20:
            raise ValueError("Incomplete historical experiment")
        ratio = uncertainty(x, y)
        results[label] = dict(
            **ratio, rsd=run["relative_sd"], iid_equivalent_n=2000 / ratio["ratio"] ** 2
        )
    return dict(
        pairs=len(deltas),
        different=int(np.count_nonzero(deltas)),
        max_abs_m2=max(map(abs, deltas)),
        results=results,
    )


def percentiles(values):
    x = np.asarray(values)
    if not np.isfinite(x).all():
        raise ValueError("Non-finite duration")
    return dict(median=float(np.median(x)), p95=float(np.percentile(x, 95)))


def charts(records):
    output = {}
    for label in LABELS:
        batches = records[label]
        warm = [r for b in batches for r in b["warm"]]
        ts = np.array([[1000 * r[k + "_s"] for k in MARKERS] for r in warm])
        if (
            len(warm) != (8 if label == "elapsed" else 24)
            or np.any(np.diff(ts[:, :-1]) < 0)
            or any(r["reason"] or not r["process_pool"] or r["solver_id"] != "LSODA" for r in warm)
        ):
            raise ValueError("Incomplete or unordered timeline")
        phases = {
            key: percentiles(ts[:, j] - ts[:, j - 1])
            for j, key in enumerate(MARKERS[1:-1], start=1)
        }
        output[label] = dict(
            n=len(warm),
            curve_ms=percentiles(ts[:, -2]),
            sensitivity_ms=percentiles(ts[:, -1]),
            outside_worker_ms=percentiles(ts[:, -2] - (ts[:, 4] - ts[:, 3])),
            phase_ms=phases,
            curve_first=sum(b["curve_first"] for b in batches),
        )
    return output


def timings(rows):
    if len({r["input_sha256"] for r in rows}) != 1 or any(
        r["requested"] != 1000 or r["valid"] != 1000 or r["completed"] != 1000 or r["workers"] != 4
        for r in rows
    ):
        raise ValueError("Expected a common set of 1,000 complete GUI trials")
    if Counter((r["engine"], r["round"]) for r in rows) != Counter(
        (e, i) for e in ENGINE for i in range(1, 10)
    ):
        raise ValueError("Missing benchmark round")
    result = {}
    for engine in ENGINE:
        selected = [r for r in rows if r["engine"] == engine]
        expected = {
            "release": "unrecorded/unrecorded",
            "lsoda": "compiled/LSODA",
            "fixed": "compiled/fixed-DOP853",
        }[engine]
        if any(
            r["paths"] != {expected: 1000}
            or not 0 < r["compute_elapsed_s"] <= r["gui_wall_through_export_s"]
            or r["seed"] != 20261207
            for r in selected
        ):
            raise ValueError(("Mistimed or mislabeled run", engine))
        a = [r["compute_elapsed_s"] for r in selected]
        b = [r["gui_wall_through_export_s"] for r in selected]
        result[engine] = dict(
            compute_s=a, wall_s=b, compute_median_s=median(a), wall_median_s=median(b)
        )
    return result


def sampling():
    rows = load(REVIEW / "sampling.json.gz")
    stats = summarize(rows)
    stats["new_80_split"] = summarize([r for r in rows if r["seed"] >= FIRST + 20], FIRST + 20)[
        "comparisons"
    ]["sobol_512_vs_random_2000"]["split_m2"]
    return stats


def check_linux(local):
    base = REVIEW / "platforms"
    linux = load(base / "linux-diagnostics.json.gz")
    if any(
        a[k] != b[k]
        for a, b in zip(local, linux, strict=True)
        for k in ("index", "project_hash", "body_hash", "input_hash")
    ):
        raise ValueError("Linux and arm64 used different projects")
    matrix = report(linux, True)
    if not native_ok(matrix):
        raise ValueError("Linux compiled diagnostics differ")
    verify(matrix, base / "linux-diagnostics.summary.json")
    verify(report(load(base / "linux-wind.json.gz"), False), base / "linux-wind.summary.json")
    mesh = load(base / "linux-mesh.json.gz")
    verify(
        dict(groups=mesh_summary(mesh["rows"]), convergence=mesh["convergence"]),
        base / "linux-mesh.summary.json",
    )


def check():
    local = load(REVIEW / "matrix.json.gz")
    check_linux(local)
    matrix = report(local, True)
    if not native_ok(matrix):
        raise ValueError("Compiled diagnostics differ")
    wind = report(load(REVIEW / "wind.json.gz"), False)
    mesh = load(REVIEW / "mesh.json.gz")
    if not matches(json.loads(json.dumps(mesh_summary(mesh["rows"]))), mesh["groups"]):
        raise ValueError("Mesh summary changed")
    descent = load(REVIEW / "descent.json")
    if not matches(descent_summary(descent["rows"]), descent["summary"]):
        raise ValueError("Descent replay changed")
    return dict(
        matrix=matrix,
        wind=wind,
        exposure=exposures(load(REVIEW / "exposure.json.gz")),
        mesh=dict(groups=mesh["groups"], convergence=mesh["convergence"]),
        dispersion=timings(load(REVIEW / "dispersion.json")),
        historical=historical(),
        sampling=sampling(),
        chart=charts(load(REVIEW / "charts.json.gz")),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save", action="store_true")
    args = parser.parse_args()
    for name, value in check().items():
        path = REVIEW / (name + ".summary.json")
        if args.save:
            path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")
        else:
            verify(value, path)
        print(name, "ok")
