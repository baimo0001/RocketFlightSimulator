"""Normalize the prespecified Teensy channels. No navigation or position fields."""

import csv
from hashlib import sha256
from pathlib import Path
from statistics import median

import numpy as np

G = 9.80665
LABELS = {
    "ICM": ("t", "xa", "ya", "za", "xg", "yg", "zg", "xm", "ym", "zm", "T"),
    "LIS": ("t", "xh", "yh", "zh"),
    "MS5": ("t", "T", "P"),
}
UNITS = (
    "ICM data in us, milli-g, deg/s, milli-T, deg C",
    "LIS data in us, g",
    "MS5 data in us, deg C, Pa",
)
COLUMNS = (
    "time_s",
    "altitude_m",
    "omega_x_rad_s",
    "omega_y_rad_s",
    "omega_z_rad_s",
    "specific_force_x_m_s2",
    "specific_force_y_m_s2",
    "specific_force_z_m_s2",
)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def parse(source):
    # Each sensor has its own timestamp. Never zip sample numbers across instruments.
    groups = {k: [] for k in LABELS}
    schema = set()
    with source.open("rb") as inp:
        for idx, raw in enumerate(inp, 1):
            if raw[:4] not in (b"ICM,", b"LIS,", b"MS5,"):
                if raw[:4] in (b"ICM ", b"LIS ", b"MS5 "):
                    schema.add(raw.decode("ascii").strip())
                continue
            parts = raw.decode("ascii").strip().split(", ")
            kind = parts[0]
            require(
                tuple(parts[1::2]) == LABELS[kind]
                and len(parts) == 1 + 2 * len(LABELS[kind]),
                f"Unexpected {kind} columns on row {idx}",
            )
            time = int(parts[2])
            numbers = list(map(float, parts[4:16:2] if kind == "ICM" else parts[4::2]))
            groups[kind].append((time, *numbers))
    require(set(UNITS) <= schema, "Unconfirmed scales")
    return {key: np.asarray(value, dtype="float64").T for key, value in groups.items()}


def trigger(signal):
    for i in range(len(signal) - 2):
        if signal[i] > 2 and signal[i + 1] > 2 and signal[i + 2] > 2:
            return i
    return None


def inspect_clock(t, lo, hi):
    require(
        np.isfinite(t).all() and len(t) >= 5 and min(np.diff(t)) > 0,
        "Invalid timestamps",
    )
    require(t[0] <= lo and t[-1] >= hi, "Window exceeds recorded clock")
    dt = np.diff(t)
    active = (t[:-1] < hi) & (t[1:] > lo)
    threshold = 10 * np.median(dt[active])
    return dict(
        total=len(t),
        selected=int(np.count_nonzero((t >= lo) & (t <= hi))),
        start_s=t[0] / 1e6,
        end_s=t[-1] / 1e6,
        dt_us=float(np.median(dt[active])),
        max_dt_us=max(dt[active]),
        full_max_dt_us=max(dt),
        full_gaps=int(np.count_nonzero(dt > 10 * np.median(dt))),
        window_gaps=int(np.count_nonzero(active & (dt > threshold))),
    )


def bounds(t, x, limit):
    over = np.flatnonzero(np.abs(x) >= limit)
    flats = np.lib.stride_tricks.sliding_window_view(x, 5)
    high_flat = np.flatnonzero(
        (np.ptp(flats, axis=1) == 0) & (np.abs(flats[:, 0]) > 0.9 * np.max(np.abs(x)))
    )
    return dict(
        absolute_max=float(np.max(np.abs(x))),
        limit=limit,
        threshold_count=len(over),
        threshold_windows=segments(t, over),
        high_repeats_5=len(high_flat),
        repeats_windows=segments(t, high_flat),
    )


def segments(t, indices):
    return [
        [t[chunk[0]], t[chunk[-1]], len(chunk)]
        for chunk in np.split(indices, np.flatnonzero(np.diff(indices) > 1) + 1)
        if len(chunk)
    ]


def select(source):
    groups = parse(source)
    it, x, y, z, gx, gy, gz = groups["ICM"]
    lt, hx, hy, hz = groups["LIS"]
    bt, _, p = groups["MS5"]
    require(
        all(np.isfinite(group).all() for group in groups.values()) and min(p) > 0,
        "Non-finite signals or pressure",
    )
    t0 = trigger(y / 1000)
    require(t0 is not None, "No ICM launch")
    origin = it[t0]
    lo, hi = origin - 1e6, origin + 30e6
    qc = dict(icm_trigger_s=origin / 1e6, icm_trigger_row=t0 + 1)
    qc["clock"] = {k: inspect_clock(a[0], lo, hi) for k, a in groups.items()}
    pad = (it >= lo) & (it < origin)
    im = (it >= lo) & (it <= hi)
    lm = (lt >= lo) & (lt <= hi)
    pressure_window = (bt >= lo) & (bt <= hi)
    baseline = np.median(groups["ICM"][1:4, pad], axis=1) / 1000
    qc["icm_pad_g_xyz"] = baseline.tolist()
    qc["axis_plausible"] = bool(
        0.8 <= baseline[1] <= 1.2 and max(abs(baseline[0]), abs(baseline[2])) < 0.3
    )
    qc["screens"] = {}
    for label, times, channels, mask, limit in (
        ("icm_g", it, [x / 1000, y / 1000, z / 1000], im, 15.9),
        ("lis_g", lt, [hx, hy, hz], lm, 190.0),
        ("gyro_deg_s", it, [gx, gy, gz], im, 1990.0),
    ):
        qc["screens"][label] = {
            k: bounds((times[mask] - origin) / 1e6, data[mask], limit)
            for k, data in zip("xyz", channels, strict=True)
        }
    p0 = np.median(p[(bt >= lo) & (bt < origin)])
    altitude = 44330.77 * (1 - (p / p0) ** 0.1902632)
    subset = altitude[pressure_window]
    tops = [median(subset[i : i + 5]) for i in range(len(subset) - 4)]
    j = tops.index(max(tops)) + 2
    require(
        2 < j < len(subset) - 3 and subset[-1] < max(tops), "MS5 peak not bracketed"
    )
    qc.update(
        pad_pressure_pa=p0,
        raw_ms5_filtered_peak_m=max(tops),
        raw_ms5_peak_s=(bt[pressure_window][j] - origin) / 1e6,
    )
    t = it[im]
    require(qc["axis_plausible"], "ICM orientation not confirmed")
    require(not qc["clock"]["MS5"]["window_gaps"], "No interpolation across an MS5 gap")
    # Native ICM grid retained, no extrapolation between asynchronous sensors.
    h = np.interp(t, bt, altitude)
    icm = np.column_stack(
        [
            t / 1e6,
            h,
            *[np.deg2rad(w[im]) for w in (gz, gx, gy)],
            *[a[im] * (G / 1000) for a in (z, x, y)],
        ]
    )
    tables = {"ICM": icm}
    qc["selected"] = "ICM"
    if qc["clock"]["LIS"]["window_gaps"]:
        qc["lis_issue"] = "No interpolation across an LIS gap"
        return qc, tables
    lis_base = np.median(hy[(lt >= lo) & (lt < origin)])
    corrected = hy - lis_base + baseline[1]
    lis_axis = np.interp(t, lt, corrected)
    native_trigger = trigger(corrected[lm])
    synced_trigger = trigger(lis_axis)
    segment = (t >= origin) & (t < origin + 250000)
    qc.update(
        lis_y_pad_g=lis_base,
        lis_trigger_delta_s=(t[synced_trigger] - origin) / 1e6
        if synced_trigger is not None
        else None,
        lis_native_delta_s=(lt[lm][native_trigger] - origin) / 1e6
        if native_trigger is not None
        else None,
        lis_direction_ratio=float(
            np.mean(np.sign(y[im][segment]) == np.sign(lis_axis[segment]))
        ),
        icm_median_initial_g=float(np.median(y[im][segment]) / 1000),
        lis_median_initial_g=float(np.median(lis_axis[segment])),
    )
    lis = icm.copy()
    lis[:, -1] = lis_axis * G
    tables["LIS"] = lis
    if synced_trigger is None or native_trigger is None:
        qc["lis_issue"] = "No matching LIS trigger"
    elif (
        min(qc["lis_median_initial_g"], qc["icm_median_initial_g"]) <= 0
        or qc["lis_direction_ratio"] != 1.0
    ):
        qc["lis_issue"] = "Direction not confirmed on the first 250 ms"
    elif max(abs(qc["lis_trigger_delta_s"]), abs(qc["lis_native_delta_s"])) > 0.02:
        qc["lis_issue"] = "Clock separation exceeds 20 ms"
    elif qc["lis_trigger_delta_s"] != 0:
        qc["lis_issue"] = "Substituting LIS changes the trigger frame"
    else:
        qc["selected"] = "LIS"
    return qc, tables


def save_csv(path, matrix):
    require(
        matrix.shape[1] == len(COLUMNS) and np.isfinite(matrix).all(),
        "Invalid standard log",
    )
    with Path(path).open("x", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(COLUMNS)
        writer.writerows(matrix)
    return sha256(Path(path).read_bytes()).hexdigest()
