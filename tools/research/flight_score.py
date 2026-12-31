"""Score the proposed 15 x 4 protocol. No parameter fitting or role selection by outcomes."""

import argparse
from collections import Counter
import json
import math
from pathlib import Path

import numpy as np


def roles(configurations):
    ids = set(configurations)
    if len(ids) != 15 or not all(isinstance(k, str) and k.strip() == k and k for k in ids):
        raise ValueError("Require 15 registered configuration groups")
    ids = sorted(ids)
    indices = np.random.Generator(np.random.PCG64(2026122003)).permutation(15)
    return {ids[i]: "calibration" if j < 5 else "validation" for j, i in enumerate(indices)}


def score(manifest, predictions, observed, intervals=None):
    groups = roles(r["configuration_id"] for r in manifest)
    ids = [r["record_id"] for r in manifest]
    if (
        len(set(ids)) != 60
        or not all(isinstance(i, str) and i.strip() == i and i for i in ids)
        or set(Counter(r["configuration_id"] for r in manifest).values()) != {4}
    ):
        raise ValueError("Expected 60 unique flights, four per group")
    lots = {}
    validation = {k: [] for k, v in groups.items() if v == "validation"}
    for r in manifest:
        group = r["configuration_id"]
        lot = r["lot_id"]
        if (
            not isinstance(lot, str)
            or not lot
            or lot.strip() != lot
            or lots.setdefault(lot, group) != group
        ):
            raise ValueError("Missing or shared motor lot")
        if groups[group] != r["role"]:
            raise ValueError("Roles differ from frozen allocation")
        if r["role"] == "validation":
            validation[group].append(r["record_id"])
    expected = {i for items in validation.values() for i in items}
    for series in (predictions, observed):
        if set(series) != expected or any(
            type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in series.values()
        ):
            raise ValueError("Require the same 40 positive, finite test heights")
    signed = {i: 100 * (predictions[i] - observed[i]) / observed[i] for i in sorted(expected)}
    if not all(map(math.isfinite, signed.values())):
        raise ValueError("Non-finite percentage error")
    errors = {i: abs(v) for i, v in signed.items()}
    x = np.array([[errors[i] for i in validation[k]] for k in sorted(validation)])
    rng = np.random.Generator(np.random.PCG64(2026122004))
    samples = np.median(x[rng.integers(10, size=(10000, 10))], axis=(1, 2))
    lo, hi = np.percentile(samples, [2.5, 97.5]).tolist()
    result = dict(
        n=40,
        groups=10,
        median_pct=float(np.median(x)),
        p90_pct=float(np.percentile(x, 90)),
        median_signed_pct=float(np.median(list(signed.values()))),
        cluster_bootstrap95_pct=[lo, hi],
        threshold_pct=10,
        decision="met" if hi <= 10 else "missed" if lo > 10 else "inconclusive",
        leave_group_out_pct={
            k: float(np.median(np.delete(x, i, axis=0))) for i, k in enumerate(sorted(validation))
        },
        per_flight_pct=errors,
        per_flight_signed_pct=signed,
    )

    if intervals is not None:
        if not isinstance(intervals, dict) or set(intervals) != expected:
            raise ValueError("Require one interval for each of the 40 blinded predictions")
        hits, widths = 0, []
        for key, bounds in intervals.items():
            if (not isinstance(bounds, list) or len(bounds) != 2
                    or not all(type(v) in (int, float) and math.isfinite(v) for v in bounds)
                    or not 0 <= bounds[0] <= bounds[1]):
                raise ValueError("Invalid predicted height interval")
            hits += int(bounds[0] <= observed[key] <= bounds[1])
            widths.append(bounds[1]-bounds[0])
        result["interval90"] = dict(covered=hits, n=40, coverage=hits/40,
                                    median_width_m=float(np.median(widths)))
    return result


def unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("Duplicate JSON key")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "manifest", type=Path, help="Array containing record_id, configuration_id, lot_id, role"
    )
    for key in ("predicted", "observed"):
        parser.add_argument(key, type=Path, help="JSON mapping validation record_id to AGL metres")
    parser.add_argument("--intervals", type=Path, help="Frozen per-flight [P5, P95] in metres")
    args = parser.parse_args()
    result = score(
        *(
            json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
            for path in (args.manifest, args.predicted, args.observed)
        ),
        intervals=(json.loads(args.intervals.read_text(encoding="utf-8"), object_pairs_hook=unique)
                   if args.intervals is not None else None)
    )
    print(json.dumps(result, indent=2, allow_nan=False))
