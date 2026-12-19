"""Replay the original matrix with a shared reference and record decision changes."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import json
import math
import multiprocessing
import os
from pathlib import Path
from unittest.mock import patch

import numpy as np

from rocket.dispersion import iter_sample_inputs
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.numerics import with_preset
from rocket.project import default_project
from tools.rules_dataset import digest
from tools.v2_invariants import fixture, SEED
from tools.verify_presets import SEED as WIND_SEED

METRICS = (
    "apogee_m",
    "flight_time_s",
    "max_alpha_deg",
    "max_alpha_all_deg",
    "max_mach",
    "minimum_static_margin_cal",
    "free_minimum_static_margin_cal",
    "minimum_damping_ratio",
    "max_natural_frequency_rad_s",
    "max_rotation_step_period_fraction",
    "max_dynamic_pressure_pa",
    "alpha_over_5_duration_s",
    "alpha_over_10_duration_s",
    "alpha_over_20_duration_s",
    "lateral_impulse_proxy_pa_s",
    "negative_margin_exposure_cal_pa_s",
    "rail_exit_alpha_deg",
    "alpha_over_5_all_duration_s",
    "lateral_impulse_proxy_all_pa_s",
)
FLAGS = ("model_flags", "launch_flags", "scope_flags", "error_flags")
DECISIONS = (
    "model_valid",
    "numerical_valid",
    "safety_pass",
    "overall_pass",
    "calibration_state",
    "error_risk",
)


def snapshot(f):
    a, s = f["assessment"], f["summary"]
    values = {k: s[k] for k in METRICS}
    if any(v is not None and not math.isfinite(v) for v in values.values()):
        raise ValueError("Non-finite diagnostic")
    return dict(
        status=f["status"],
        events=[e["event"] for e in f["events"]],
        times_s=[e["time_s"] for e in f["events"]],
        xy=[f["east_m"], f["north_m"]] if f["status"] == "landed" else None,
        metrics=values,
        flags={k: sorted(set(a[k])) for k in FLAGS},
        decisions=dict(
            **{k: a[k] for k in DECISIONS},
            valid_subsonic=f["valid_subsonic"],
            stable=f["statically_stable"],
            alpha_gt_10=None if s["max_alpha_deg"] is None else s["max_alpha_deg"] > 10,
            mach_ge_08=s["max_mach"] >= 0.8,
        ),
        **{k: f[k] for k in ("solver_id", "calc_path", "period_retries", "period_caps")},
    )


def run(item):
    i, env = item
    if env is None:
        p, names, env = fixture(i, "matrix"), ("reference", "fast", "python"), {}
    else:
        p, names = default_project(), ("reference", "fast")
        p["body"]["drag_model"] = "geometry"
        p["wind"].update(speed_m_s=5.0, gust_enabled=bool(i % 2))
    motor = build_motor(p)
    row = dict(
        index=i,
        physics=p["attitude"]["physics"],
        gust=p["wind"]["gust_enabled"],
        body_hash=digest(p["body"]),
        project_hash=digest(p),
        input_hash=digest(env),
    )
    for name in names:
        pure = name == "python"
        project = with_preset(p, "reference" if pure else name)
        if name == "reference" and project != p:
            raise ValueError("Project no longer matches reference preset")
        with patch.dict(os.environ, NEBULA_PURE_PYTHON="1" if pure else "0"):
            f = integrate_flight(project, motor, dict(env, skip_risk=True), retain_samples=False)
        if f["calc_path"] != ("python" if pure else "compiled") or not f["solver_id"].startswith(
            "LSODA"
        ):
            raise ValueError((i, name, f["calc_path"], f["solver_id"]))
        row[name] = snapshot(f)
    return row


def distribution(series):
    if not series:
        return dict(n=0, maximum=None, p99=None, worst=None)
    index, largest = max(series, key=lambda pair: pair[1])
    return dict(
        n=len(series),
        maximum=largest,
        worst=index,
        p99=float(np.percentile([x[1] for x in series], 99)),
    )


def compare(rows, candidate):
    pairs = [(r["index"], r["reference"], r[candidate]) for r in rows]
    mismatches, flag_flips, landings, event_times = [], [], [], []
    changes, counts, flags = Counter(), Counter(), Counter()
    outliers, endpoint_outliers = [], []
    missing, series = {k: [] for k in METRICS}, {k: [] for k in METRICS}
    for i, a, b in pairs:
        if (a["status"], a["events"]) != (b["status"], b["events"]):
            mismatches.append(i)
        else:
            event_times.append(
                (
                    i,
                    max(abs(x - y) for x, y in zip(a["times_s"], b["times_s"], strict=True)),
                )
            )
        if a["xy"] is not None and b["xy"] is not None:
            landings.append((i, 1000 * math.dist(a["xy"], b["xy"])))
            if not all(
                math.isclose(x, y, rel_tol=1e-8, abs_tol=1e-6)
                for x, y in zip(a["xy"], b["xy"], strict=True)
            ):
                endpoint_outliers.append(i)
        if a["flags"] != b["flags"]:
            flag_flips.append(i)
        for k in FLAGS:
            left, right = set(a["flags"][k]), set(b["flags"][k])
            counts[k] += int(left != right)
            for sign, names in (("+", right - left), ("-", left - right)):
                flags.update(k + ":" + sign + name for name in names)
        for k in a["decisions"]:
            changes[k] += int(a["decisions"][k] != b["decisions"][k])
        for k in METRICS:
            x, y = a["metrics"][k], b["metrics"][k]
            if x is None or y is None:
                if x != y:
                    missing[k].append(i)
                continue
            series[k].append((i, abs(x - y)))
            if not math.isclose(x, y, rel_tol=1e-8, abs_tol=1e-6):
                outliers.append(i)
    return dict(
        n=len(rows),
        diagnostic_tolerance={"rtol": 1e-8, "atol": 1e-6},
        status_counts=Counter(a["status"] for _, a, _ in pairs),
        landing_mm=distribution(landings),
        endpoint_rows_outside_tolerance=len(endpoint_outliers),
        event_time_s=distribution(event_times),
        status_or_order_mismatch=mismatches,
        flag_set_agreement=1 - len(flag_flips) / len(rows),
        flag_flip_indices=flag_flips,
        flag_groups=counts,
        flag_changes=flags,
        decision_flips=changes,
        missing_value_changes={k: v for k, v in missing.items() if v},
        diagnostics={k: distribution(v) for k, v in series.items()},
        diagnostic_rows_outside_tolerance=len(set(outliers)),
        solvers=Counter(b["solver_id"] for _, _, b in pairs),
        period_retry_flights=sum(b["period_retries"] > 0 for _, _, b in pairs),
    )


def report(rows, matrix):
    if len(rows) != 1000 or [r["index"] for r in rows] != list(range(1000)):
        raise ValueError("Incomplete ordered population")
    if matrix and len({r["body_hash"] for r in rows}) != 1000:
        raise ValueError("Duplicate geometry")
    groups = {"all": rows}
    if matrix:
        groups.update(
            {
                name: [r for r in rows if r["physics"] == name]
                for name in ("standard", "openrocket23")
            }
        )
        groups["compat_gust"] = [r for r in groups["openrocket23"] if r["gust"]]
    else:
        groups.update(calm=rows[::2], gust=rows[1::2])
    summaries = {name: compare(batch, "fast") for name, batch in groups.items()}
    summary = dict(seed=SEED if matrix else WIND_SEED, fast_vs_reference=summaries)
    if matrix:
        summary["python_vs_compiled_reference"] = compare(rows, "python")
    return summary


def native_ok(summary):
    d = summary["python_vs_compiled_reference"]
    return not (
        d["status_or_order_mismatch"]
        or d["flag_flip_indices"]
        or any(d["decision_flips"].values())
        or d["missing_value_changes"]
        or d["diagnostic_rows_outside_tolerance"]
        or d["landing_mm"]["n"] != 956
        or d["endpoint_rows_outside_tolerance"]
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--wind", action="store_true")
    args = parser.parse_args()
    config = dict(seed=WIND_SEED, trials=1000, wind_speed_mean_m_s=5.0)
    inputs = iter_sample_inputs(config) if args.wind else [None] * 1000
    with ProcessPoolExecutor(args.workers, mp_context=multiprocessing.get_context("spawn")) as pool:
        rows = []
        for row in pool.map(run, enumerate(inputs)):
            rows.append(row)
            if len(rows) % 100 == 0:
                print(len(rows), flush=True)
    stats = report(rows, not args.wind)
    args.output.write_text(json.dumps(dict(summary=stats, rows=rows), allow_nan=False))
    args.output.with_suffix(".summary.json").write_text(
        json.dumps(stats, indent=2, allow_nan=False)
    )
    for name, values in stats["fast_vs_reference"].items():
        print(name, values["landing_mm"], values["flag_set_agreement"])
    standard = stats["fast_vs_reference"]["all" if args.wind else "standard"]
    if (
        standard["status_or_order_mismatch"]
        or standard["landing_mm"]["p99"] >= 5.0
        or standard["landing_mm"]["n"] != (1000 if args.wind else 478)
    ):
        raise SystemExit("Standard fast/reference endpoint or event regression")
    if not args.wind and not native_ok(stats):
        raise SystemExit("Mismatch between compiled and Python diagnostics")
