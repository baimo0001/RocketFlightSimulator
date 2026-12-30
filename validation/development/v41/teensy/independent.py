"""Scalar cross-check of the product's time alignment and metrics on these two logs."""

from bisect import bisect_right
from math import fsum, hypot, sqrt
from statistics import median

METRICS = ("roll_rad_s", "angular_speed_rad_s", "axial_m_s2")
G = 9.80665


def trigger(values):
    count = 0
    for i, value in enumerate(values):
        count = count + 1 if value > 2 * G else 0
        if count == 3:
            return i - 2
    raise ValueError("No three-sample launch")


def squared_mean_root(values):
    return sqrt(fsum(value * value for value in values) / len(values))


def verify(matrix, flight, comparison):
    """Read the normalized matrix and model output directly, without product helpers."""
    rows = matrix.tolist()
    launch = trigger(row[7] for row in rows)
    reference = rows[launch][0]
    pad = median(row[1] for row in rows[:launch])
    heights = [row[1] for row in rows[launch:]]
    filtered = [sorted(heights[j : j + 5])[2] for j in range(len(heights) - 4)]
    peak = max(filtered)
    j = filtered.index(peak)
    if not (0 < j < len(filtered) - 1 and peak > max(pad, heights[-1], filtered[-1])):
        raise ValueError("Missing ascent or descent")
    peak_time = rows[launch + j + 2][0] - reference
    measured = peak - pad
    sim = flight["samples"]
    sim_zero = sim[trigger(row["specific_force_z_m_s2"] for row in sim)]["time_s"]
    times = [row["time_s"] - sim_zero for row in sim]
    events = {ev["event"]: ev["time_s"] - sim_zero for ev in flight["events"]}
    low = max(0, rows[0][0] - reference, times[0], events["rail_exit"])
    high = min(
        peak_time,
        rows[-1][0] - reference,
        times[-1],
        events["apogee"],
        *(t for kind, t in events.items() if kind.endswith("separation")),
    )
    selected = [(r[0] - reference, r) for r in rows if low <= r[0] - reference < high]
    predicted = flight["summary"]["apogee_m"]
    checks = {
        "log_trigger_s": reference,
        "simulation_trigger_s": sim_zero,
        "window_start_s": low,
        "window_stop_exclusive_s": high,
        "log_samples": len(rows),
        "samples": len(selected),
        "measured_apogee_m": measured,
        "measured_apogee_time_s": peak_time,
        "simulated_apogee_m": predicted,
        "simulated_apogee_time_s": events["apogee"],
        "difference_apogee_m": predicted - measured,
        "difference_apogee_time_s": events["apogee"] - peak_time,
        "apogee_absolute_pct": 100 * abs(predicted - measured) / measured,
    }
    maxima = {"clock_s": 0.0, "value": 0.0}

    def check(key, expected, actual, clock=False):
        delta = abs(expected - actual)
        if not delta <= (1e-9 if clock else 1e-8):
            raise ValueError(
                f"Independent check failed for {key}, discrepancy {delta:.12g}"
            )
        category = "clock_s" if clock else "value"
        maxima[category] = max(maxima[category], delta)

    def signals(row):
        xyz = [row[f"omega_{axis}_rad_s"] for axis in "xyz"]
        return xyz[2], hypot(*xyz), row["specific_force_z_m_s2"]

    errs = {k: [] for k in METRICS}
    sim_roll = []
    before = 0
    for (t, row), point in zip(selected, comparison["aligned"], strict=True):
        check("time_s", t, point["time_s"], True)
        i = bisect_right(times, t) - 1
        if not (0 <= i < len(times) - 1):
            raise ValueError("Comparison would extrapolate")
        fraction = (t - times[i]) / (times[i + 1] - times[i])
        left, right = signals(sim[i]), signals(sim[i + 1])
        observed = row[4], hypot(*row[2:5]), row[7]
        before += t < events["deployment"]
        for key, a, b, obs in zip(METRICS, left, right, observed, strict=True):
            model = (1 - fraction) * a + fraction * b
            if key == "roll_rad_s":
                sim_roll.append(model)
            check(key, model, point["simulated_" + key])
            check(key, obs, point["measured_" + key])
            check(key, model - obs, point["error_" + key])
            errs[key].append(model - obs)
    for key, values in errs.items():
        checks["rmse_" + key] = squared_mean_root(values)
    for key, expected in checks.items():
        check(
            key,
            expected,
            comparison["summary"][key],
            key.endswith("_s") and "rad" not in key,
        )
    return {
        "max_absolute_discrepancy": maxima,
        "max_absolute_simulated_roll_rad_s": max(map(abs, sim_roll)),
        "nominal_deployment_s": events["deployment"],
        "samples_at_or_after_nominal_deployment": len(selected) - before,
        "pre_nominal_deployment_only": {
            "samples": before,
            **{"rmse_" + k: squared_mean_root(v[:before]) for k, v in errs.items()},
        },
    }
