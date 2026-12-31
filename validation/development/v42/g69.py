"""Post-hoc diagnosis only. Fetch digest-locked inputs outside the checkout."""

import argparse
import json
from pathlib import Path
from statistics import median

import numpy as np
from scipy.optimize import brentq
from scipy.stats import spearmanr

from rocket import port_fit
from rocket.atmosphere import G0
from rocket.flight import simulate
from rocket.flight_log import FORCES, simulation_channels
from rocket.motor import build_motor
from rocket.project import ProjectError
from validation.development.v41.public import compare
from validation.development.v41.public.review.instruments import (
    fip,
    body_integral,
    raven,
)


def predict(p, factor=1.0, stretch=1.0):
    q = port_fit._scaled(p, factor, stretch)
    motor = build_motor(q)
    f = simulate(q, motor, ascent_only=True)
    if f["status"] != "apogee":
        raise ValueError("incomplete trajectory")
    data, origin, _, _ = simulation_channels(f)
    t = data["time_s"] - origin
    return dict(
        factor=factor,
        stretch=stretch,
        impulse_ns=motor.total_impulse_ns,
        axial_m_s=body_integral(t, data[FORCES[2]]),
        height_2s_m=float(np.interp(2.0, t, data["altitude_m"])),
        peak_m=f["summary"]["apogee_m"],
        time_s=f["summary"]["apogee_time_s"] - origin,
    )


def replay(path, p):
    primary = compare.raven(path, None)
    record = raven(path, primary)
    t, g = fip(path)["Axial Accel (Gs)"]
    tb, h = fip(path)["[Altitude (Baro-Ft-AGL)]"]
    origin = primary["start_s"]
    base = h[tb < origin]
    h = (h - (median(base) if len(base) >= 5 else 0)) * 0.3048
    dv = record["axial_0_to_2_body_integral_m_s"]
    row = dict(
        file=path.name,
        measured_m_s=dv,
        pad_axial_g=record["pad_axial_g"],
        lateral_g=record["lateral_rms_0p3_to_2_g"],
        baro_2s_m=float(np.interp(origin + 2, tb, h)),
        peak_m=primary["observed_m"],
        peak_s=record["peak_after_trigger_s"],
    )
    p["body"]["powered_base_diameter_m"] = 0.0
    row["nominal"] = predict(p)
    row["shell"] = predict(
        dict(p, body=dict(p["body"], powered_base_diameter_m=p["motor"]["diameter_m"]))
    )
    row["gap_pct"] = 100 * (1 - dv / row["nominal"]["axial_m_s"])
    try:
        trace = port_fit._trace_factory(p, "axial", 400, None)
        _, factor, stretch, bias, clock = port_fit._fit_acceleration(
            t, g * G0, {}, trace, build_motor(p).burnout_time, None
        )
        row["fit"] = dict(predict(p, factor, stretch), bias_m_s2=bias, ignition_s=clock)
    except ProjectError as e:
        row["rejected"] = str(e)
    factor = brentq(lambda k: predict(p, k)["axial_m_s"] - dv, 0.5, 1.1, xtol=1.0e-7)
    row["integral"] = predict(p, factor)
    for key in ("nominal", "shell", "fit", "integral"):
        if key not in row:
            continue
        r = row[key]
        r["error_pct"] = 100 * (r["peak_m"] / row["peak_m"] - 1)
        r["error_s"] = r["time_s"] - row["peak_s"]
    return row


def summarize(rows):
    out = {}
    for key in ("nominal", "shell", "fit", "integral"):
        selected = [r for r in rows if key in r]
        diff = [r[key]["error_pct"] for r in selected]
        dt = [r[key]["error_s"] for r in selected]
        lat = [r["lateral_g"] for r in selected]
        out[key] = dict(n=len(diff))
        if diff:
            out[key].update(
                median_abs_pct=median(map(abs, diff)),
                over=sum(1 for x in diff if x > 0),
                median_time_s=median(dt),
                median_abs_time_s=median(map(abs, dt)),
                late=sum(1 for x in dt if x > 0),
                lateral_rank=float(spearmanr(lat, diff).statistic)
                if len(lat) > 2
                else None,
            )
    return out


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("cache", type=Path)
    cli.add_argument("jar", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--fetch", action="store_true")
    args = cli.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    projects, motors, logs = compare.inputs(args.cache, args.jar, args.fetch)
    rows = []
    for path in logs:
        if path.name.startswith("G69_"):
            p, _ = compare.project(path.name, projects, motors)
            row = replay(path, p)
            print(row, flush=True)
            rows.append(row)
    if len(rows) != 11:
        raise ValueError("incomplete sample")
    summary = summarize(rows)
    print(summary)
    with args.output.open("x", encoding="utf8") as stream:
        json.dump(
            dict(summary=summary, records=rows),
            stream,
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        )
        stream.write("\n")


if __name__ == "__main__":
    main()
