"""Independent checks on the G69 Raven, SLCF and GGA exports. No position data retained."""

import csv
from statistics import median

import numpy as np

from validation.development.v41.public.compare import gps


def check(condition, message):
    if not condition:
        raise ValueError(message)


def fip(path):
    """Raven compresses an inactive triplet to two empty fields, even mid-row."""
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.reader(source)
        labels = next(reader)[1::3]
        check(len(set(labels)) == len(labels) == 16, "Unknown Raven column layout")
        data = {label: [] for label in labels}
        for line, row in enumerate(reader, 2):
            if not row:
                continue
            i = 0
            for name in labels:
                if row[i] == "":
                    check(row[i + 1] == "", f"Missing FIP timestamp at line {line}")
                    i += 2
                    continue
                time, value, status = row[i : i + 3]
                check(
                    len(status) == 5 and status[0] == "b",
                    f"Unexpected FIP status at line {line}",
                )
                data[name].append(
                    (float(time), float("nan") if value == "-1.#QNAN" else float(value))
                )
                i += 3
            check(i == len(row), f"Unexpected FIP row width at line {line}")
    return {k: np.asarray(rows).T for k, rows in data.items()}


def middle5(x):
    # Deliberately independent of the windowed NumPy implementation.
    return np.array([sorted(x[i : i + 5])[2] for i in range(len(x) - 4)])


def body_integral(t, force):
    """Trapezoid over sensor time [0, 2] s with exact boundary interpolation."""
    check(t[0] <= 0 and t[-1] >= 2, "Incomplete initial interval")
    grid = np.r_[0.0, t[(t > 0) & (t < 2)], 2.0]
    values = np.interp(grid, t, force)
    return float(np.sum((values[:-1] + values[1:]) * np.diff(grid)) / 2)


def raven(path, primary):
    rows = fip(path)
    ta, a = rows["Axial Accel (Gs)"]
    tb, b = rows["[Altitude (Baro-Ft-AGL)]"]
    tp, pressure = rows["Baro (Atm)"]
    tasl, asl = rows["[Altitude (Baro-Ft-ASL)]"]
    tl, lat = rows["Lateral Accel (Gs)"]
    missing = [k for k, (_, values) in rows.items() if not np.isfinite(values).all()]
    optional = {
        "[Velocity (Accel-Ft/Sec)]",
        "[Velocity (Accel-MPH)]",
        "[Altitude (Accel-Ft)]",
    }
    check(set(missing).issubset(optional), "Missing raw sensor data")
    for t, _ in ((ta, a), (tb, b), (tp, pressure), (tasl, asl), (tl, lat)):
        check(np.isfinite(t).all() and min(np.diff(t)) > 0, "Invalid clock")
    check(
        np.array_equal(tb, tp) and np.array_equal(tb, tasl) and min(pressure) > 0,
        "Pressure, AGL, ASL not on the same clock",
    )
    i0 = next(i for i in range(len(a) - 2) if min(a[i : i + 3]) > 2)
    origin = ta[i0]
    base = b[tb < origin]
    alt = (b - (median(base) if len(base) >= 5 else 0)) * 0.3048
    clean = middle5(alt)
    peak = int(np.argmax(clean)) + 2
    check(
        clean[peak - 2] == primary["observed_m"]
        and origin == primary["start_s"]
        and tb[peak] == primary["log_peak_s"]
        and len(tb) == primary["height_n"]
        and max(alt) == primary["raw_m"],
        "Raven peak or trigger differs from the primary series",
    )
    # The pressure and altitude fields share a sensor. This checks units, not independence.
    alt_isa = 44330.77 * (1 - (pressure / pressure[0]) ** 0.1902632)
    t = ta - origin
    lateral = lat[(tl >= origin + 0.3) & (tl < origin + 2)]
    low = next(j for j in np.flatnonzero(t >= 0.5) if np.all(a[j : j + 10] < 1))
    return {
        "raven_peak_m": clean[peak - 2],
        "peak_after_trigger_s": tb[peak] - origin,
        "raven_terminal_2s_median_m": median(alt[tb > tb[-1] - 2]),
        "raven_raw_minus_smoothed_m": max(alt) - clean[peak - 2],
        "raven_agl_asl_shift_range_m": float(np.ptp((asl - b) * 0.3048)),
        "raven_pressure_ratio_peak_m": max(middle5(alt_isa)),
        "pad_axial_g": median(a[:i0]),
        "baro_before_trigger": len(base),
        "lateral_rms_0p3_to_2_g": float(np.sqrt(np.mean(lateral**2))),
        "axial_0_to_2_body_integral_m_s": body_integral(t, a * 9.80665),
        "axial_first_below_1g_10_frames_s": t[low],
        "axial_all_max_t_s": t[np.argmax(a)],
        "missing_derived_channels": missing,
    }


def slcf(path, raven_m):
    lines = path.read_text(encoding="ascii").splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("Data:"))
    meta = dict(line.split(": ", 1) for line in lines[1:start] if ": " in line)
    check(
        lines[0].strip() == "PerfectFlite SLCF" and meta["Apogee"].endswith("' AGL"),
        "Unexpected secondary altimeter or units",
    )
    t, ft, *_ = np.asarray(list(csv.reader(lines[start + 1 :])), dtype=float).T
    check(
        len(t) == int(meta["NumSamps"])
        and min(np.diff(t)) > 0
        and np.isfinite(ft).all(),
        "Invalid secondary barometric trajectory",
    )
    alt = ft * 0.3048
    filtered = middle5(alt)
    i = int(np.argmax(filtered)) + 2
    height = filtered[i - 2]
    check(
        2 < i < len(t) - 3 and height > 0 and alt[-1] < height and t[-1] > t[i] + 1,
        "Unbracketed secondary peak",
    )
    return {
        "slcf_file": path.name,
        "slcf_n": len(t),
        "slcf_sample_interval_s": median(np.diff(t)),
        "slcf_peak_m": height,
        "slcf_max_raw_m": max(alt),
        "slcf_header_m": float(meta["Apogee"].split("'")[0]) * 0.3048,
        "slcf_peak_s_local": t[i],
        "slcf_drogue_s_local": float(meta["Drogue At"].split()[0]),
        "slcf_terminal_2s_median_m": median(alt[t > t[-1] - 2]),
        "raven_minus_slcf_m": raven_m - height,
        "sensor_abs_pct_of_raven": 100 * abs(height / raven_m - 1),
    }


def gnss(paths):
    results = []
    for path in sorted(paths):
        row = dict(file=path.name)
        try:
            row.update(gps(path))
        except ValueError as exc:
            row["excluded"] = str(exc)
        results.append(row)
    return results
