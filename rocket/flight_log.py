"""Time-aligned validation of a primary-body IMU record, with optional read-only ascent diagnosis."""

import math

import numpy as np

from .atmosphere import G0
from .measurements import inspect_csv
from .project import ProjectError

RATES = tuple(f"omega_{axis}_rad_s" for axis in "xyz")
FORCES = tuple(f"specific_force_{axis}_m_s2" for axis in "xyz")
REQUIRED = ("time_s", "altitude_m", *RATES, *FORCES)
OPTIONAL = (
    "rail_exit_speed_m_s",
    "rail_exit_time_s",
    "landing_east_m",
    "landing_north_m",
    "accel_limit_m_s2",
    "gyro_limit_rad_s",
)
METRICS = (
    ("roll_rad_s", "滚转角速度", "rad/s"),
    ("angular_speed_rad_s", "总角速度", "rad/s"),
    ("axial_m_s2", "轴向比力", "m/s²"),
)


def _value(row, key, number):
    try:
        value = float(row[key])
    except ValueError:
        value = math.nan
    # Reject corrupt sensor encodings before taking differences, norms and squares.
    if not math.isfinite(value) or abs(value) > 1e13:
        raise ProjectError(f"飞控日志数据行 {number} 的 {key} 缺失或数值无效")
    return value


def read_flight_log(path):
    record = inspect_csv(path)
    missing = [k for k in REQUIRED if k not in record["columns"]]
    if missing:
        raise ProjectError(
            "飞控 CSV 缺少列 "
            + "、".join(missing)
            + "。请确认角速度用 rad/s，比力用 m/s²，+Z 指向箭头。"
        )
    rows = record.pop("rows")
    fields = REQUIRED + (("pressure_pa",) if "pressure_pa" in record["columns"] else ())
    data = np.empty((len(rows), len(fields)))
    observed = {}
    for i, row in enumerate(rows):
        data[i] = [_value(row, k, i + 1) for k in fields]
        for k in OPTIONAL:
            if row.get(k, "").strip():
                value = _value(row, k, i + 1)
                if observed.setdefault(k, value) != value:
                    raise ProjectError(f"{k} 只接受同一次飞行的单个确认值")
    if any(observed.get(k, 1) <= 0 for k in ("gyro_limit_rad_s", "accel_limit_m_s2")):
        raise ProjectError("传感器量程必须为正数")
    reversal = np.flatnonzero(np.diff(data[:, 0]) <= 0)
    if len(reversal):
        i = int(reversal[0])
        raise ProjectError(
            f"飞控日志 time_s 必须严格递增。数据行 {i+1} 到 {i+2} "
            f"从 {data[i, 0]:.12g} s 变为 {data[i+1, 0]:.12g} s，请核对原始时钟"
        )
    if ("landing_east_m" in observed) != ("landing_north_m" in observed):
        raise ProjectError("实测落点须同时提供 landing_east_m 和 landing_north_m")
    if observed.get("rail_exit_speed_m_s", 0.0) < 0:
        raise ProjectError("实测离轨速度不能为负")
    return dict(
        record, data=dict(zip(fields, data.T, strict=True)), observed=observed
    )


def _clock_gaps(t):
    # Subtracting large absolute timestamps rounds each interval by up to one
    # clock ULP. Allow for both the measured interval and ten median intervals.
    dt = np.diff(t)
    rounding = 12 * np.spacing(float(np.max(np.abs(t))))
    return dt > 10 * np.median(dt) + rounding


def trigger_index(t, axial, name):
    """First run of three consecutive samples over 2g. Ignore isolated spikes."""
    high = axial > 2.0 * G0
    starts = np.flatnonzero(high[:-2] & high[1:-1] & high[2:])
    if len(starts) == 0:
        raise ProjectError(
            f"{name}未找到连续三帧轴向比力大于 2g，请检查量程、方向、单位和采样间隔"
        )
    i = int(starts[0])
    if i == 0:
        raise ProjectError(f"{name}起始即超过 2g，缺少起飞前记录，无法确定起飞时刻")
    # Include the last pre-trigger sample. A long gap across the threshold
    # leaves the alignment undefined even when the first three readings are high.
    if np.any(_clock_gaps(t)[i - 1 : i + 2]):
        raise ProjectError(f"{name}起飞阈值附近有超过中位采样间隔 10 倍的空隙，无法对时")
    return i


def _peak(t, altitude, start, warnings, gaps=None):
    if start < 3:
        warnings.append("起飞前静止样本不足 3 帧，不计算实测峰高。")
        return None, None
    zero = float(np.median(altitude[:start]))
    if len(altitude) >= start + 5:
        filtered = np.median(
            np.lib.stride_tricks.sliding_window_view(altitude[start:], 5), axis=1
        )
        i = int(np.argmax(filtered))
        height = float(filtered[i] - zero)
        if (
            i > 0
            and i < len(filtered) - 1
            and height > 0
            and altitude[-1] < filtered[i]
            and filtered[-1] < filtered[i]
        ):
            # The preceding window and the first lower one after a flat top
            # establish the rise and fall. Do not join them across missing data.
            if gaps is None:
                gaps = _clock_gaps(t)
            if np.any(gaps):
                descent = i + 1 + int(np.argmax(filtered[i + 1:] < filtered[i]))
                if np.any(gaps[start + i - 1 : start + descent + 4]):
                    warnings.append("峰顶附近有时间空隙，无法确认完整峰顶，峰高与峰时留空。")
                    return None, None
            return height, float(t[start + i + 2])
    warnings.append("高度没有完整峰顶和下降段，峰高与峰时留空。")
    return None, None


def _first_separation(events):
    return min(
        (e["time_s"] for e in events
         if e["event"] == "separation" or e["event"].endswith("_separation")),
        default=math.inf,
    )


def simulation_channels(flight):
    rows = flight.get("samples")
    if not rows or FORCES[2] not in rows[0]:
        raise ProjectError("请选择六自由度工程，先运行一次包含采样的仿真")
    data = {k: np.array([r[k] for r in rows], dtype=float) for k in REQUIRED}
    t = data["time_s"]
    start = trigger_index(t, data[FORCES[2]], "仿真")
    origin = float(t[start])
    events = flight["events"]
    rail = next((e["time_s"] for e in events if e["event"] == "rail_exit"), None)
    if rail is None:
        raise ProjectError("仿真未离轨，无法进行飞控对比")
    peak = min((e["time_s"] for e in events if e["event"] == "apogee"), default=t[-1])
    stop = min(peak, _first_separation(events))
    return data, origin, rail - origin, float(stop - origin)


def _channels(data):
    return (
        data[RATES[2]],
        np.hypot(np.hypot(data[RATES[0]], data[RATES[1]]), data[RATES[2]]),
        data[FORCES[2]],
    )


def _curve_errors(sim, actual, sim_t, log_t, keep, stats):
    series = {"time_s": log_t[keep]}
    for (key, _, _), x, y in zip(
        METRICS, _channels(sim), _channels(actual), strict=True
    ):
        observed = y[keep]
        prediction = np.interp(series["time_s"], sim_t, x)
        error = prediction - observed
        stats["rmse_" + key] = float(np.sqrt(np.mean(error**2))) if len(error) else None
        series["measured_" + key] = observed
        series["simulated_" + key] = prediction
        series["error_" + key] = error
    return [
        dict(zip(series, map(float, row), strict=True))
        for row in zip(*series.values(), strict=True)
    ]


def _difference(stats, key, real, predicted):
    stats["measured_" + key] = real
    stats["simulated_" + key] = predicted
    stats["difference_" + key] = (
        None if real is None or predicted is None else float(predicted - real)
    )


def compare_flight_log(flight, record, *, project=None):
    """Compare on the measured clock, restricted to common free ascent before separation."""
    sim, sim_origin, rail, stop = simulation_channels(flight)
    data, obs = record["data"], record["observed"]
    t = data["time_s"]
    start = trigger_index(t, data[FORCES[2]], "实测")
    origin = float(t[start])
    log_t, sim_t = t - origin, sim["time_s"] - sim_origin
    warnings = []
    gaps = _clock_gaps(t)
    height, peak_time = _peak(log_t, data["altitude_m"], start, warnings, gaps)
    if np.any(gaps):
        warnings.append("日志有超过中位采样间隔 10 倍的时间空隙，未填补缺测。")
    if "rail_exit_time_s" in obs:
        exit_t = obs["rail_exit_time_s"] - origin
        if (
            exit_t < 0
            or exit_t > log_t[-1]
            or (peak_time is not None and exit_t >= peak_time)
        ):
            raise ProjectError("实测离轨时刻应使用日志原时钟，并处于起飞与峰顶之间")
        rail = max(rail, exit_t)
    else:
        warnings.append("未记录实测离轨时刻，比较窗口按仿真离轨时刻开始。")
    lo = max(0.0, float(log_t[0]), float(sim_t[0]), rail)
    hi = min(stop, float(sim_t[-1]), float(log_t[-1]))
    if peak_time is not None:
        hi = min(hi, peak_time)
    elif (data["altitude_m"][-1] <= data["altitude_m"][start]
          or np.any(np.diff(data["altitude_m"][start:]) < 0)):
        warnings.append("实测上升区间无法确认，角速度与比力误差留空。")
        hi = -1.0
    keep = (log_t >= lo) & (log_t < hi)
    # At separation the integrator emits the *new* vehicle's sample. Never
    # interpolate the old body's IMU channels through this discontinuity.
    separation = _first_separation(flight["events"])
    if math.isfinite(separation):
        n = int(np.searchsorted(sim["time_s"], separation, side="left"))
        last = sim_t[n - 1] if n else -math.inf
        if np.any(keep & (log_t > last)):
            warnings.append("分离帧已切换箭体，曲线仅核对至分离前最后一个仿真采样点。")
            keep &= log_t <= last
    stats = dict(
        log_trigger_s=origin,
        simulation_trigger_s=sim_origin,
        log_samples=len(t),
        samples=int(keep.sum()),
        window_start_s=lo if keep.any() else None,
        window_stop_exclusive_s=hi if keep.any() else None,
    )
    if not keep.any():
        warnings.append("没有共同的离轨后上升区间，不外推。")
    curves = _curve_errors(sim, data, sim_t, log_t, keep, stats)
    s = flight["summary"]
    predicted_time = s.get("primary_apogee_time_s", s.get("apogee_time_s"))
    predicted_height = (
        s.get("primary_apogee_m", s.get("apogee_m"))
        if predicted_time is not None
        else None
    )
    _difference(stats, "apogee_m", height, predicted_height)
    _difference(
        stats,
        "apogee_time_s",
        peak_time,
        None if predicted_time is None else predicted_time - sim_origin,
    )
    _difference(
        stats,
        "rail_exit_speed_m_s",
        obs.get("rail_exit_speed_m_s"),
        s.get("rail_exit_speed_m_s"),
    )
    stats["apogee_absolute_pct"] = (
        None
        if height is None or predicted_height is None
        else 100 * abs(predicted_height - height) / height
    )
    landed = flight["status"] == "landed"
    for axis in ("east", "north"):
        key = "landing_" + axis + "_m"
        _difference(stats, key, obs.get(key), flight[axis + "_m"] if landed else None)
    stats["landing_error_m"] = None
    if landed and "landing_east_m" in obs:
        stats["landing_error_m"] = math.hypot(
            stats["difference_landing_east_m"], stats["difference_landing_north_m"]
        )
    if not landed:
        warnings.append("仿真未完成触地，不计算落点差。")
    from .flight_diagnosis import diagnose
    return dict(
        diagnosis=diagnose(flight, record, stats, project),
        source_name=record["source_name"],
        source_sha256=record["source_sha256"],
        summary=stats,
        warnings=warnings,
        aligned=curves,
    )


def attach_log(result, path):
    comparison = compare_flight_log(result["flight"], read_flight_log(path), project=result.get("project"))
    return dict(result, flight_log=comparison)
