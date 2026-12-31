"""Read-only, single-body ascent diagnostics. No changes to the trajectory or project."""

import math

import numpy as np
from scipy.optimize import least_squares

from . import port_fit
from .atmosphere import G0
from .motor import trapezoid
from .environment import Environment
from .project import ProjectError


def _quality(t, data, peak, limits):
    if peak is None:
        raise ProjectError("需记录完整峰顶与下降段")
    keep = t <= peak
    dt = np.diff(t[keep])
    step = float(np.median(dt))
    if step > 0.05001 or np.max(dt) > 1.8 * step:
        raise ProjectError("上升段采样不足 20 Hz 或疑似丢帧")
    pad = (t < -0.03) & (t >= -1)
    z = data["specific_force_z_m_s2"]
    if pad.sum() < 5 or t[0] > -0.1:
        raise ProjectError("起飞前需至少 0.1 秒、5 帧静止记录")
    base = float(np.median(z[pad]))
    if abs(base / G0 - 1) > 0.15 or np.std(z[pad]) > 0.12 * G0:
        raise ProjectError("起飞前轴向读数偏离 1 g 或基线不稳")
    for prefix, unit, key in [
        ("specific_force", "m_s2", "accel_limit_m_s2"),
        ("omega", "rad_s", "gyro_limit_rad_s"),
    ]:
        for axis in "xyz":
            series = data[f"{prefix}_{axis}_{unit}"][keep]
            if np.max(np.abs(series)) >= limits.get(key, math.inf) * 0.995:
                raise ProjectError("加速度计或陀螺达到声明量程，疑似饱和")
            if prefix == "specific_force":
                for extreme in (max(series), min(series)):
                    if abs(extreme) > 2 * G0 and np.any(
                        np.all(
                            np.lib.stride_tricks.sliding_window_view(
                                series == extreme, 4
                            ),
                            axis=1,
                        )
                    ):
                        raise ProjectError("加速度极值连续四帧相同，疑似削顶饱和")
    return base / G0, step


def _integral(t, a, end):
    if t[0] > 0 or end <= 0 or end > t[-1]:
        raise ProjectError("动力段覆盖不足")
    x = np.r_[0.0, t[(t > 0) & (t < end)], end]
    return float(trapezoid(np.interp(x, t, a), x))


def _coast(t, h, start, peak, mass, density, gravity):
    """Fit height directly, avoiding two noisy finite differences.

    For v' = -g-k v² the ascending solution is a log-cosine arc.
    k is effective over this interval, not a correction to the drag model.
    """
    mask = (t >= start) & (t <= peak - 0.1)
    x = t[mask]
    y = h[mask]
    if len(x) < 20 or np.ptp(x) < 1.2 or np.ptp(y) < 15:
        raise ProjectError("滑行段太短，无法辨识等效阻力面积")
    x = x - x[0]
    stride = max(1, len(x) // 2000)
    x, y = x[::stride], y[::stride]
    v0 = gravity * x[-1]

    def residual(theta):
        offset, v, k = theta
        angle = np.arctan(v * np.sqrt(k / gravity))
        end = angle - np.sqrt(gravity * k) * x
        return offset + np.log(np.maximum(np.cos(end), 1.0e-12) / np.cos(angle)) / k - y

    fit = least_squares(
        residual,
        [y[0], v0, 0.002],
        bounds=([-np.inf, 0.0, 1.0e-7], [np.inf, 600.0, 0.1]),
        x_scale="jac",
        loss="soft_l1",
        f_scale=0.35,
    )
    k = float(fit.x[2])
    rms = float(np.sqrt(np.mean(fit.fun**2)))
    if (
        not fit.success
        or any(fit.active_mask)
        or rms > max(0.8, 0.015 * np.ptp(y))
        or np.linalg.matrix_rank(fit.jac) < 3
    ):
        raise ProjectError("滑行高度与近竖直模型不符，无法可靠估计阻力")
    se = math.sqrt(max(0, float(np.linalg.pinv(fit.jac.T @ fit.jac)[2, 2]))) * rms
    if se > 0.2 * k:
        raise ProjectError("滑行阻力估计不稳定")
    return float(2 * mass * k / density), rms, int(mask.sum())


def _estimate(flight, record, stats, project):
    from .flight_log import FORCES, _first_separation

    data = record["data"]
    t = data["time_s"] - stats["log_trigger_s"]
    peak = stats["measured_apogee_time_s"]
    base, step = _quality(t, data, peak, record["observed"])
    events = flight["events"]
    end = stats["simulated_apogee_time_s"]
    zero = stats["simulation_trigger_s"]
    if (
        end is None
        or _first_separation(events) <= end + zero
        or any(
            e["event"] == "deployment" and e["time_s"] < end + zero - 1.0e-6
            for e in events
        )
    ):
        raise ProjectError("仅支持峰顶前无分离、无开伞的单级飞行")
    burns = [e["time_s"] for e in events if e["event"] == "burnout"]
    if len(burns) != 1 or not 0 < burns[0] - zero < min(peak, end) - 0.2:
        raise ProjectError("无法确定单级燃尽与独立滑行区间")
    burn = burns[0]
    rows = [r for r in flight["samples"] if r["time_s"] <= zero + end]

    def channel(k):
        return np.array([r[k] for r in rows])

    ts = channel("time_s")
    if np.sum(ts <= burn) < 10 or burn < 10 * step:
        raise ProjectError("燃烧段采样过少")
    z = data[FORCES[2]]
    h = data["altitude_m"] - np.median(data["altitude_m"][t < 0])
    if np.max(channel("mach")) >= 0.8:
        raise ProjectError("Mach ≥ 0.8 超出适用范围")
    if "pressure_pa" in data:
        port_fit._data(
            dict(
                time_s=t,
                pressure_pa=data["pressure_pa"],
                acceleration_m_s2=z,
                acceleration_kind="axial",
            )
        )
    # Reuse the robust motor/clock estimator, but interpolate the existing
    # 6-DOF force trace. No second integrator runs on a GUI export thread.
    thrust = channel("thrust_n") / channel("mass_kg")
    axial = channel(FORCES[2])
    remainder = axial - thrust

    def trace(factor, stretch):
        # First-order dynamic-pressure scaling with the speed increment.
        return ts * stretch, thrust * factor + np.where(
            ts <= 0.00001, remainder, remainder * (factor * stretch) ** 2
        )

    _, factor, stretch, bias, ignition = port_fit._fit_acceleration(
        t, z, {}, trace, burn, None
    )
    actual = ignition + stretch * burn
    nominal = burn - zero
    if not 0 < actual < peak - 0.2 or abs(ignition + zero) > max(0.1, 0.1 * burn):
        raise ProjectError("时钟与燃尽估计不可靠")
    raw = _integral(t, z, actual)
    predicted = _integral(ts - zero, axial, nominal)
    if predicted <= 0 or raw <= 0:
        raise ProjectError("轴向积分无效")
    power = (t >= 0) & (t <= actual)
    lateral = np.hypot(data[FORCES[0]], data[FORCES[1]])
    rms = float(np.sqrt(np.mean(lateral[power] ** 2)) / G0)
    gap = 100 * (1 - factor * stretch)
    result = dict(
        status="ok",
        unknown_limits=[
            label
            for key, label in (
                ("gyro_limit_rad_s", "陀螺"),
                ("accel_limit_m_s2", "加速度计"),
            )
            if key not in record["observed"]
        ],
        pad_g=base,
        sample_hz=1 / step,
        measured_burnout_s=actual,
        simulated_burnout_s=nominal,
        measured_axial_integral_m_s=raw,
        simulated_axial_integral_m_s=predicted,
        # A scalar approximation only. A body-axis accelerometer does not
        # measure gravity, and a rotating axis is not an inertial frame.
        measured_vertical_delta_v_m_s=raw - G0 * actual,
        simulated_vertical_delta_v_m_s=predicted - G0 * nominal,
        axial_gap_pct=100 * (1 - raw / predicted),
        equivalent_gap_pct=gap,
        power_deficit=gap > 2,
        axial_bias_m_s2=bias,
        ignition_after_trigger_s=ignition,
        lateral_rms_g=rms,
        disturbance=rms > 0.5,
        pressure_available="pressure_pa" in data,
    )
    notes = ["估计基于工程质量。推力偏低和质量偏大无法单独区分。"]
    if rms > 0.5:
        notes.append("横向扰动偏大，可能有姿态变化、振动或安装偏心。")
    # Estimate matching one-dimensional effective areas on both trajectories.
    coast_start = max(actual, nominal) + 0.15
    coast_end = min(peak, end)
    model = (ts - zero >= coast_start) & (ts - zero <= coast_end)
    if not model.any():
        raise ProjectError("缺少共同滑行段")
    mass = float(np.median(channel("mass_kg")[model]))
    density = channel("density_kg_m3")
    alt = channel("altitude_m")
    gravity = float(axial[0])
    if abs(gravity - G0) > 0.1:
        gravity = G0
    rho = float(np.mean(density[model]))
    if "pressure_pa" in data and project is not None:
        air = Environment.from_project(project)
        ambient = [
            air.at(project["launch"]["altitude_m"] + float(y)).pressure for y in alt
        ]
        mask = (t >= coast_start) & (t <= coast_end)
        ratio = data["pressure_pa"][mask] / np.interp(h[mask], alt, ambient)
        if not len(ratio) or not 0.75 < np.median(ratio) < 1.25:
            raise ProjectError("气压与高度不符，请检查单位和基准")
        rho *= float(np.median(ratio))
    try:
        sim, _, _ = _coast(
            ts - zero,
            alt,
            coast_start,
            coast_end,
            mass,
            float(np.mean(density[model])),
            gravity,
        )
        measured, err, n = _coast(t, h, coast_start, coast_end, mass, rho, gravity)
        delta = 100 * (measured / sim - 1)
        result.update(
            measured_cda_m2=measured,
            simulated_cda_m2=sim,
            cda_difference_pct=delta,
            coast_rms_m=err,
            coast_frames=n,
            coast_start_s=coast_start,
            coast_stop_s=coast_end - 0.1,
        )
        if abs(delta) > 5:
            notes.append("滑行段等效阻力面积有偏差，需排查风、姿态、质量及静压口误差。")
    except ProjectError as exc:
        result["status"] = "partial"
        notes.append("滑行段无法分解，" + str(exc))
    if not all(math.isfinite(v) for v in result.values() if isinstance(v, float)):
        raise ProjectError("非有限估计值")
    return dict(result, notes=notes)


def diagnose(flight, record, stats, project):
    try:
        return _estimate(flight, record, stats, project)
    except (ValueError, ArithmeticError, np.linalg.LinAlgError) as exc:
        return dict(status="unavailable", notes=["无法分解，" + str(exc)])
