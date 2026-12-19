"""Replay both recovery clocks on each native runner with identical entry and forces."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from itertools import combinations
import json
import math
from pathlib import Path
import platform
from unittest.mock import patch

import numpy as np

from rocket import recovery23
from tools.ci import compatibility, paired_platforms

FROZEN = Path("validation/development/review/descent_entries.json")


def endpoint(sol):
    if not any(sol.t_events):
        raise ValueError("No landing")
    return [float(sol.y[0, -1]), float(sol.y[1, -1]), float(sol.t[-1])]


def capture(item):
    index, common = item
    record = {}
    descent = recovery23.descent

    def observe(rhs, start, end, y, names, cancel, **clock):
        if record or clock["gust_step_s"] != 0.1 or clock["max_step_s"] != 0.04:
            raise ValueError(("Missing gust clock or unexpected segment", index, clock))
        new = descent(rhs, start, end, y, names, cancel, **clock)
        old = descent(rhs, start, end, y, names, cancel)
        knots = np.arange(math.floor(start / 0.1) + 1, math.ceil(new.t[-1] / 0.1)) * 0.1
        interior = knots[(knots > start + 1e-12) & (knots < new.t[-1] - 1e-12)]
        if not np.isin(interior, new.t).all() or np.max(np.diff(new.t)) > 0.04 + 1e-12:
            raise ValueError(("Missed knot or exceeded configured step", index))
        record.update(
            entry=[start, *y[:6].tolist()],
            old=endpoint(old),
            new=endpoint(new),
            old_steps=old.nfev,
            new_steps=new.nfev,
            old_over_gust=int(np.sum(np.diff(old.t) > 0.1 + 1e-12)),
        )
        if common:
            # Use the fully deployed dynamics with a common deployment epoch.
            # The actual chute timer may differ by microseconds on another runner.
            from rocket.accelerator import bind
            from tools.v2_step_trace import model
            from tools.v2_invariants import fixture
            from tools.rules_dataset import digest

            dyn, stop = model(dict(index=index, entry=common, project_hash=digest(fixture(index))))
            evaluate = bind(dyn, False)
            z = np.array([*common[1:], 0.0, 0.0, 1.0, 0.0, 0.0, 0.0])
            args = evaluate, common[0], stop, z, names, cancel
            record["common_old"] = endpoint(descent(*args))
            record["common_new"] = endpoint(descent(*args, **clock))
        return new

    with patch.object(recovery23, "descent", observe):
        row = compatibility.capture(index)
    if record["new"] != [*row["xy"], row["time_s"]]:
        raise ValueError("Observed result differs from reported result")
    return dict(**row, replay=record)


def stats(series):
    return dict(
        maximum=max(series),
        p99=float(np.percentile(series, 99)),
        above_mm_or_ms=sum(x > 0.001 for x in series),
    )


def compare(left, right):
    report = compatibility.paired(left, right)
    controls = {}
    for method in ("entry", "old", "new", "common_old", "common_new"):
        n = 90 if method.startswith("common") else 600
        pairs = [
            (x["replay"][method], y["replay"][method])
            for x, y in zip(left[:n], right[:n], strict=True)
        ]
        if method == "entry":
            controls[method] = dict(
                time_s=stats([abs(a[0] - b[0]) for a, b in pairs]),
                position_m=stats([math.dist(a[1:4], b[1:4]) for a, b in pairs]),
                velocity_m_s=stats([math.dist(a[4:], b[4:]) for a, b in pairs]),
            )
            continue
        dist = [math.dist(a[:2], b[:2]) for a, b in pairs]
        time = [abs(a[-1] - b[-1]) for a, b in pairs]
        controls[method] = dict(horizontal_m=stats(dist), time_s=stats(time))
        if method == "new":
            original = dict(
                p99_m=float(np.percentile(dist[:90], 99)),
                max_m=max(dist[:90]),
                p99_s=float(np.percentile(time[:90], 99)),
                max_s=max(time[:90]),
            )
    return dict(compatibility=original, expanded=report, controls=controls)


def collect(folder):
    records = {}
    for name, machine in zip(
        paired_platforms.PLATFORMS,
        (("Windows", "AMD64"), ("Darwin", "arm64"), ("Darwin", "x86_64")),
        strict=True,
    ):
        data = json.loads((folder / (name + ".json")).read_bytes())
        if (data["system"], data["arch"]) != machine:
            raise ValueError((name, data["arch"]))
        records[name] = data["rows"]
    pairs = {a + "/" + b: compare(records[a], records[b]) for a, b in combinations(records, 2)}
    result = dict(pairs=pairs)
    result["retrospective_exceedances"] = paired_platforms.check(
        result, json.loads(paired_platforms.BASELINE.read_bytes())
    )
    result["candidate_failures"] = [
        [name, group]
        for name, pair in pairs.items()
        for group, g in pair["expanded"].items()
        if not g["within_candidate"]
    ]
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--collect", type=Path)
    args = parser.parse_args()
    if args.collect:
        result = collect(args.collect)
        print(json.dumps(result))
    else:
        common = {r["index"]: r["entry"] for r in json.loads(FROZEN.read_bytes())}
        if list(common) != compatibility.INDICES[:90]:
            raise ValueError("Changed comparison cohort")
        with ProcessPoolExecutor(3) as pool:
            rows = list(pool.map(capture, [(i, common.get(i)) for i in compatibility.INDICES]))
        result = dict(arch=platform.machine(), system=platform.system(), rows=rows)
    args.output.write_text(json.dumps(result, allow_nan=False, indent=2))
    if args.collect and (result["retrospective_exceedances"] or result["candidate_failures"]):
        raise SystemExit("Compatibility envelope exceeded")
