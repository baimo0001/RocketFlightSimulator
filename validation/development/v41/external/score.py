"""Verify the freeze, then score a fresh M2b run using only the standard library."""

import argparse
import csv
from hashlib import sha256
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def check_freeze():
    manifest = read(HERE / "frozen.json")
    required = {
        "plan.md", "inputs.json", "exploration.md", "first.json", "first-curves.csv",
        "OpenRocket41.java", "common.py", "rfs41.py", "rocketpy41.py", "measure.py",
        "decision.md", "limits.json", "score.py",
    }
    if manifest.keys() != required:
        raise ValueError("Unexpected freeze manifest")
    for name, expected in manifest.items():
        if digest(HERE / name) != expected:
            raise ValueError(f"Frozen file changed: {name}")


def read_curves(path, records):
    data = {k: {} for k in records if "/matched/" in k}
    gap = read(HERE / "inputs.json")["curve_compare_s"]
    with path.open(encoding="ascii", newline="") as f:
        for row in csv.DictReader(f):
            key = row["run"]
            m = records[key]["metrics"]
            t, rate = float(row["time_s"]), float(row["roll_rad_s"])
            n = round(t / gap)
            if (
                not math.isclose(t, n * gap, abs_tol=1e-12)
                or not m["free_start_s"] < t < min(m["peak_s"], m["deployment_s"])
                or not math.isfinite(rate)
                or n in data[key]
            ):
                raise ValueError(f"Invalid sample: {key} {t}")
            data[key][n] = rate
    for k, curve in data.items():
        if not curve or list(curve) != list(range(min(curve), max(curve) + 1)):
            raise ValueError(f"Incomplete angular curve: {k}")
    return data


def recompute(key, records, curves):
    _, name, _, branch = key.split("/")
    ref = f"RFS/{name}/matched/{branch}"
    a, b = (records[k]["metrics"] for k in (ref, key))
    common = sorted(curves[ref].keys() & curves[key].keys())
    delta = [curves[ref][n] - curves[key][n] for n in common]
    if not common:
        raise ValueError(f"No shared grid for {key}")
    result = {
        "samples": len(common),
        "peak_s": a["peak_s"] - b["peak_s"],
        "max_alpha_deg": a["max_alpha_deg"] - b["max_alpha_deg"],
        "landing_distance_m": math.hypot(a["east_m"] - b["east_m"], a["north_m"] - b["north_m"]),
        "roll_rmse_rad_s": math.sqrt(math.fsum(x * x for x in delta) / len(delta)),
        "roll_max_abs_rad_s": max(map(abs, delta)),
    }
    for field in ("rail_m_s", "peak_m", "max_speed_m_s"):
        if a[field] is None and b[field] is None and field == "rail_m_s" and branch == "booster":
            continue
        result[field + "_pct"] = 100 * (a[field] - b[field]) / b[field]
    return result


def score(work):
    check_freeze()
    rules = read(HERE / "limits.json")
    first = read(HERE / "first.json")
    run = read(work / "run.json")
    if run["freeze_sha256"] != digest(HERE / "frozen.json"):
        raise ValueError("Run does not use this freeze")
    inputs = read(HERE / "inputs.json")
    if run["jar_sha256"] != inputs["jar_sha256"] or run["rocketpy"] != inputs["rocketpy_version"]:
        raise ValueError("Unexpected external solver")
    for filename in ("observations.json", "curves.csv"):
        if digest(work / filename) != run["sha256"][filename]:
            raise ValueError(f"Run file changed: {filename}")
    actual = read(work / "observations.json")
    for group in ("records", "differences"):
        if first[group].keys() != actual[group].keys():
            raise ValueError(f"Incomplete or unexpected {group}")
    curves = read_curves(work / "curves.csv", actual["records"])
    failures = []
    pairs = {}
    count = 0
    for key in rules["pairs"]:
        checked = recompute(key, actual["records"], curves)
        saved = actual["differences"][key]
        # The text archive stores 12 significant digits. Score the unrounded
        # result only after it agrees with independent CSV and scalar arithmetic.
        for name, value in checked.items():
            if not math.isclose(value, saved[name], abs_tol=1e-9, rel_tol=0):
                raise ValueError(f"Inconsistent difference: {key} {name}")
        row = {"samples": saved["samples"], "metrics": {}}
        for name, limit in rules["absolute_limits"].items():
            if name in rules["not_applicable"].get(key, []):
                if saved[name] is not None:
                    raise ValueError(f"Unexpected observation: {key} {name}")
                row["metrics"][name] = {"pass": None, "value": None}
                continue
            value = saved[name]
            ok = math.isfinite(value) and abs(value) <= limit
            row["metrics"][name] = {"pass": ok, "value": value, "limit": limit}
            if not ok:
                failures.append([key, name])
            count += 1
        pairs[key] = row
    return {
        "pairs": pairs,
        "applicable": count,
        "passed": count - len(failures),
        "failed": failures,
        "all_passed": not failures,
        "observations_equal_first": first == actual,
        "curves_equal_first": digest(work / "curves.csv") == digest(HERE / "first-curves.csv"),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    result = score(parser.parse_args().work)
    print(json.dumps(result, indent=2, allow_nan=False, sort_keys=True))
    raise SystemExit(0 if result["all_passed"] else 1)
