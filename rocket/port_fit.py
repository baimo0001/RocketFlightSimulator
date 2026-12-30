"""Estimate one flight's effective motor curve and static port error from two channels."""
from copy import deepcopy
import csv
from functools import lru_cache
import hashlib
import json
from pathlib import Path

# Preview and calibration can start on different threads. Import the same
# module first so SciPy initializes once before either loads other subpackages.
from .motor import build_motor

import numpy as np
from scipy.ndimage import median_filter
from scipy.optimize import least_squares

from .kernel import integrate_flight
from .port_log import event_delays
from .project import ProjectError, save_project, validate_project, without_source_fields
from .recovery_search import calibrate_time_gain, gain_summary

_DELAY_LABELS = dict(liftoff_delay_s='起飞检测', filter_delay_s='气压等效延迟',
                     delay_s='机构动作', inflation_time_s='充伞时间')


def _check(cancel):
    if cancel and cancel():
        raise ProjectError('计算已取消')


def _signature(project):
    blob = json.dumps(without_source_fields(project), sort_keys=True, ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(blob.encode()).hexdigest()


def _rms(x):
    return float(np.sqrt(np.mean(np.square(x))))


def _curve_project(project, notes):
    p = deepcopy(without_source_fields(project))
    if p['attitude']['physics'] == 'legacy16':
        raise ProjectError('首飞标定需要标准模型或 OpenRocket 兼容模型')
    if p['motor']['mode'] == 'computed':
        motor = build_motor(p)
        # Preserve the tabulated mass history and introduce a zero-load origin
        # because the internal ballistics model starts directly at finite thrust.
        curve = np.column_stack((motor.time, motor.thrust, motor.remaining)).tolist()
        curve[0][0] = min(1.e-8, curve[1][0]/2)
        curve.insert(0, [0., 0., motor.propellant_mass_kg])
        p['motor'].update(mode='curve', curve=curve, propellant_mass_kg=motor.propellant_mass_kg)
        notes.append('应用后计算型发动机改用等效推力曲线，保留剩余质量列，建议另存新项目。')
    return p


def _scaled(p, factor, stretch):
    curve = [[t*stretch, f*factor, *mass] for t, f, *mass in p['motor']['curve']]
    return dict(p, motor=dict(p['motor'], curve=curve))


def _trace_factory(p, kind, hz, cancel):
    """The pre-deployment trajectory is independent of the new recovery decision."""
    probe = dict(p, separation=dict(p['separation'], enabled=False),
                 recovery=dict(p['recovery'], mode='apogee', sample_hz=hz, static_pressure_cp=0.,
                               time_gain_m_s=0., main=dict(p['recovery']['main'], enabled=False)))
    acc_key = 'axial_specific_force_m_s2' if kind == 'axial' else 'vertical_acceleration_m_s2'

    @lru_cache(maxsize=5)
    def trace(factor, stretch):
        _check(cancel)
        case = _scaled(probe, factor, stretch)
        motor = build_motor(case)
        sim = integrate_flight(case, motor, dict(skip_risk=True, record_sensor=True),
                               retain_samples=False, ascent_only=True)
        frames = sim.get('sensor_samples', [])
        if sim['status'] != 'apogee' or len(frames) < 12:
            raise ProjectError('模型无法重放完整上升段，请核对质量、推力、发射条件及仿真时长')
        keys = ('time_s', acc_key, 'ambient_pressure_pa', 'dynamic_pressure_pa', 'altitude_m')
        return tuple(np.array([s[k] for s in frames]) for k in keys)
    return trace


def _data(record):
    values = [np.asarray(record[k], dtype=float) for k in ('time_s', 'pressure_pa', 'acceleration_m_s2')]
    t, p, a = values
    if (t.ndim != 1 or not 24 <= len(t) <= 200000 or p.shape != t.shape or a.shape != t.shape
            or not all(np.all(np.isfinite(x)) for x in values) or np.any(np.diff(t) <= 0.)
            or np.any(p <= 0.) or record['acceleration_kind'] not in ('axial', 'vertical')):
        raise ProjectError('需要至少 24 帧同一时钟、严格递增的有效气压和加速度记录')
    if np.ptp(median_filter(p, 3)) < 10. or np.ptp(median_filter(a, 3)) < 3.:
        raise ProjectError('气压或加速度缺少可辨识的变化，请核对单位和完整上升段')
    return values


def _initial_clock(t, a, ref, events):
    model_t, model_a = ref[:2]
    if 'ignition' in events:
        return events['ignition']
    if 'liftoff' in events:
        return events['liftoff']-model_t[0]
    # A short sustained rise avoids interpreting an isolated electrical spike as launch.
    smooth = median_filter(a, 3)
    peak = float(np.max(smooth))
    start = model_a[0]
    if peak <= start+1.:
        raise ProjectError('找不到起飞加速段，请检查轴向正负号、加速度类型及测量单位')
    idx = np.flatnonzero(smooth >= start + .2*(peak-start))[0]
    j = np.flatnonzero(model_a >= start + .2*(max(model_a)-start))[0]
    return float(t[idx]-model_t[j])


def _fit_acceleration(t, a, events, trace, burn, cancel):
    ref = trace(1., 1.)
    guess = _initial_clock(t, a, ref, events)
    free_clock = 'ignition' not in events and 'liftoff' not in events
    lo = guess - min(.5, burn)
    hi = min(guess + 1.5*burn, events.get('apogee', t[-1]), events.get('command', t[-1]))
    use = np.flatnonzero((t >= lo) & (t <= hi))
    if len(use) < 12 or t[use[0]] > guess+.2*burn or t[use[-1]] < guess+.85*burn:
        raise ProjectError('记录缺少起飞或燃尽附近的数据，请检查事件的时间基准')
    use = use[::max(1, len(use)//1500)]
    x, observations = t[use], a[use]
    clock_span = min(.6, .35*burn)
    lower = [.4, .6, -4.]
    upper = [1.8, 1.4, 4.]
    initial = [1., 1., 0.]
    if free_clock:
        lower.append(-clock_span)
        upper.append(clock_span)
        initial.append(0.)

    def origin(theta, times):
        if 'ignition' not in events and 'liftoff' in events:
            return events['liftoff']-times[0]
        return guess + (theta[3] if free_clock else 0.)

    def residual(theta):
        _check(cancel)
        times, accel = trace(float(theta[0]), float(theta[1]))[:2]
        return np.interp(x-origin(theta, times), times, accel) + theta[2] - observations

    # Use physical parameter increments to avoid differentiating solver roundoff.
    def jacobian(theta):
        base = residual(theta)
        columns = []
        for i, step in enumerate((2.e-4, 1.e-4, 1.e-4, 1.e-5)[:len(theta)]):
            test = theta.copy()
            test[i] += step
            columns.append((residual(test)-base)/step)
        return np.column_stack(columns)

    fit = least_squares(residual, initial, jac=jacobian, bounds=(lower, upper),
                        loss='soft_l1', f_scale=.6, x_scale='jac', max_nfev=35, ftol=2.e-7)
    if not fit.success or any(fit.active_mask) or np.linalg.matrix_rank(fit.jac) < len(initial):
        raise ProjectError('推力或时间对齐无法可靠拟合，请检查点火时刻、质量及原始推力曲线')
    factor, stretch, bias = map(float, fit.x[:3])
    model = trace(factor, stretch)
    if _rms(fit.fun) > max(3., .20*np.ptp(model[1])):
        raise ProjectError('加速度与推力模型不相符，请检查轴向、单位、质量、推力曲线和时钟')
    return model, factor, stretch, bias, float(origin(fit.x, model[0]))


def _fit_pressure(t, pressure, model, fixed_lag, cancel):
    times, _, static, q, _ = model
    if np.ptp(q) < 5.:
        raise ProjectError('动压变化太小，无法辨识静压系数')
    use = slice(None, None, max(1, len(t)//2500))
    x, y = t[use], pressure[use]
    lag = fixed_lag if fixed_lag is not None else 0.
    q0 = np.interp(x-lag, times, q)
    diff = y - np.interp(x-lag, times, static)
    cp, offset = np.linalg.lstsq(np.column_stack((q0, np.ones_like(q0))), diff, rcond=None)[0]
    initial = [float(np.clip(cp, -1.9, 1.9)), float(offset)]
    lower, upper = [-2., -np.inf], [2., np.inf]
    if fixed_lag is None:
        initial.append(.015)
        lower.append(-.15)
        upper.append(.5)

    def residual(theta):
        _check(cancel)
        dt = theta[2] if fixed_lag is None else fixed_lag
        return np.interp(x-dt, times, static+theta[0]*q)+theta[1]-y

    fit = least_squares(residual, initial, bounds=(lower, upper), loss='soft_l1',
                        f_scale=6., x_scale='jac', ftol=1.e-10)
    if not fit.success or any(fit.active_mask) or np.linalg.matrix_rank(fit.jac) < len(initial):
        raise ProjectError('气压记录无法区分静压系数与延迟，请检查压力单位、时钟或提供独立气压对时事件')
    cp, offset = map(float, fit.x[:2])
    lag = float(fit.x[2]) if fixed_lag is None else float(fixed_lag)
    covariance = np.linalg.pinv(fit.jac.T @ fit.jac) * np.sum(fit.fun**2)/(len(x)-len(initial))
    se = np.sqrt(np.maximum(0., np.diag(covariance)))
    return cp, offset, lag, float(se[0]), float(se[2]) if fixed_lag is None else None


def _select_delays(events, lag, lag_se, notes, lift):
    delays = event_delays(events)
    sources = {k: '配对事件' for k in delays}
    if 'liftoff_detected' in events and 'liftoff' not in events:
        dt = float(events['liftoff_detected']-lift)
        if dt >= 0.:
            delays['liftoff_delay_s'] = dt
            sources['liftoff_delay_s'] = '检测事件减模型起飞时刻'
            notes.append('未提供实际起飞时刻，起飞检测延迟依赖加速度时钟和拟合模型。')
        else:
            notes.append('检测事件早于模型起飞时间，未应用该延迟。')
    if 'filter_delay_s' not in delays:
        if lag_se is None or lag_se > .04 or lag < -max(.005, 2*lag_se):
            notes.append('气压相对加速度的延迟不稳定或为负，保留项目的额外滤波延迟。请提供独立气压对时记录。')
        else:
            delays['filter_delay_s'] = max(0., lag)
            sources['filter_delay_s'] = '相对加速度拟合'
            if lag < 2*lag_se:
                notes.append('气压滞后与零的差异不明显，拟合出的微小延迟需独立复核。')
    missing = [_DELAY_LABELS[k] for k in _DELAY_LABELS if k not in delays]
    if missing:
        notes.append('缺少可辨识的延迟，保留项目值：' + '、'.join(missing) + '。')
    return delays, sources


def _trial_rows(t, pressure, a, model, origin, cp, offset, lag, bias, motor):
    times, acc, static, dynamic, altitude = model
    local = t-origin
    source = local-lag
    ambient = np.interp(source, times, static)
    q = np.interp(source, times, dynamic)
    pr = ambient + cp*q + offset
    af = np.interp(local, times, acc)+bias
    fields = dict(time_s=t, flight_time_s=local, pressure_pa=pressure, fitted_pressure_pa=pr,
                  pressure_residual_pa=pressure-pr, acceleration_m_s2=a, fitted_acceleration_m_s2=af,
                  acceleration_residual_m_s2=a-af, effective_thrust_n=np.interp(local, motor.time, motor.thrust),
                  altitude_m=np.interp(local, times, altitude), ambient_at_pressure_time_pa=ambient,
                  dynamic_at_pressure_time_pa=q, static_port_error_pa=cp*q)
    return ([dict(zip(fields, map(float, row), strict=True)) for row in zip(*fields.values(), strict=True)],
            _rms(pressure-pr), _rms(a-af))


def _with_trigger(fitted, trigger):
    if trigger is None:
        raise ProjectError('未得到可用的上升定高方案，不能写入门限')
    result = deepcopy(fitted)
    result['recovery'].update(mode='ascent_altitude', deploy_altitude_m=trigger['trigger_m'],
                              time_reference_s=trigger['time_reference_s'], time_gain_m_s=trigger['time_gain_m_s'])
    validate_project(result)
    return result


def apply_port_fit(project, row, *, include_trigger=True):
    """Return an independent project. Never multiply an already rescaled curve again."""
    if _signature(project) != row['project_signature']:
        raise ProjectError('项目参数已变化，请按当前项目重新标定')
    result = deepcopy(row['fitted_project'])
    if include_trigger:
        return _with_trigger(result, row['trigger'])
    validate_project(result)
    return result


def calibrate_port(project, record, *, cancel=None, progress=None):
    """Fit observed ascent, then solve the next flight using only the fitted project."""
    _check(cancel)
    validate_project(project)
    notes = list(record.get('warnings', ()))
    p = _curve_project(project, notes)
    events = record.get('events', {})
    delays = event_delays(events)
    t, pressure, a = _data(record)
    kind = record['acceleration_kind']
    initial_motor = build_motor(p)
    hz = min(400., max(200., round(1./np.median(np.diff(t)))), 999900./p['solver']['max_time_s'])
    trace = _trace_factory(p, kind, hz, cancel)
    model, factor, stretch, bias, origin = _fit_acceleration(t, a, events, trace, initial_motor.burnout_time, cancel)
    lift, end = origin+model[0][0], origin+model[0][-1]
    if 'liftoff' in events and abs(events['liftoff']-lift) > .05:
        raise ProjectError('起飞事件与拟合时间相差超过 50 ms，请核对点火和起飞时钟')
    if 'apogee' in events and abs(events['apogee']-end) > max(.2, .08*(end-lift)):
        raise ProjectError('最高点事件与拟合上升轨迹不相符，请核对时间基准和项目参数')
    limit = min(end+1/hz, events.get('apogee', end+1/hz), events.get('command', end+1/hz))
    mask = (t >= lift-.5) & (t <= limit)
    t, pressure, a = t[mask], pressure[mask], a[mask]
    if len(t) < 24 or t[-1] < lift+.85*(end-lift) or np.max(np.diff(t)) > .15*(end-lift):
        raise ProjectError('上升记录不完整，请包含起飞、燃尽并持续至接近最高点，检查是否有大段漏采')
    cp, offset, lag, cp_se, lag_se = _fit_pressure(t-origin, pressure, model, delays.get('filter_delay_s'), cancel)
    if cp_se > .05 or not np.isfinite(cp_se):
        raise ProjectError('静压系数不确定性过大，无法可靠回写。请核对压力量程、基准、时钟和风场')
    delays, sources = _select_delays(events, lag, lag_se, notes, lift)
    fitted = _scaled(p, factor, stretch)
    fitted['recovery'].update(static_pressure_cp=cp, **delays)
    if fitted['motor'].pop('measurement', None) is not None:
        notes.append('标定曲线是拟合结果，应用后会解除原推力测量记录的关联，原文件保持不变。')
    if fitted.pop('flight_calibration', None) is not None:
        notes.append('旧高度计阻力标定记录与新推力曲线不再匹配，应用时移除旧标定关联，保留阻力参数。')
    motor = build_motor(fitted)
    samples, prms, arms = _trial_rows(t, pressure, a, model, origin, cp, offset, lag, bias, motor)
    if prms > max(25., .06*np.ptp(model[2])) or arms > max(1., .05*np.ptp(model[1])):
        notes.append('拟合残差偏大，请核查传感器量程、阻力、质量和风场，检查逐帧残差后再使用。')
    if 'ignition' not in events:
        notes.append('点火时间由上升模型与加速度记录对齐估计，包含记录时钟偏移。')
    if lag_se is not None and lag_se > .02:
        notes.append('气压滞后和静压系数可能互相补偿，建议提供独立的压力对时事件后复算。')
    trigger = error = None
    _check(cancel)
    try:
        trigger = calibrate_time_gain(fitted, cancel=cancel, progress=progress)
        _with_trigger(fitted, trigger)
    except ProjectError as exc:
        _check(cancel)
        error = str(exc)
        trigger = None
    _check(cancel)
    return dict(static_pressure_cp=cp, static_pressure_cp_se=cp_se, thrust_factor=factor,
                burn_time_factor=stretch, total_impulse_ns=motor.total_impulse_ns,
                original_impulse_ns=initial_motor.total_impulse_ns, burnout_time_s=motor.burnout_time,
                pressure_offset_pa=offset, pressure_lag_s=lag, pressure_lag_se_s=lag_se,
                acceleration_bias_m_s2=bias, acceleration_kind=kind, ignition_time_s=origin,
                estimated_liftoff_time_s=float(lift), pressure_rmse_pa=prms, acceleration_rmse_m_s2=arms,
                delays=delays, delay_sources=sources, warnings=notes, trigger=trigger, trigger_error=error,
                samples=samples, fitted_project=fitted, project_signature=_signature(project),
                record={k: v for k, v in record.items() if k not in ('time_s','pressure_pa','acceleration_m_s2')},
                original_count=len(record['time_s']))


def fit_summary(row):
    """Keep measured pairs, estimated quantities and unchanged project values separate."""
    p = row['fitted_project']
    r = p['recovery']
    lines = [f"有效上升记录 {len(row['samples'])} / {row['original_count']} 帧 · 点火对齐 {row['ignition_time_s']:.5f} s",
             f"静压系数 Cp = {row['static_pressure_cp']:+.5f}，局部标准误 {row['static_pressure_cp_se']:.5f}",
             f"气压常偏 {row['pressure_offset_pa']:+.1f} Pa · 加速度零偏 {row['acceleration_bias_m_s2']:+.3f} m/s²",
             f"推力 ×{row['thrust_factor']:.5f} · 燃时 ×{row['burn_time_factor']:.5f} · 燃尽 {row['burnout_time_s']:.4f} s",
             f"总冲 {row['original_impulse_ns']:.3f} → {row['total_impulse_ns']:.3f} N·s",
             f"残差 RMS  气压 {row['pressure_rmse_pa']:.2f} Pa， 加速度 {row['acceleration_rmse_m_s2']:.3f} m/s²", '']
    for key, title in _DELAY_LABELS.items():
        source = row['delay_sources'].get(key, '保留原值')
        lines.append(f"{title}  {1000*r[key]:.2f} ms  ·  {source}")
    if row['pressure_lag_se_s'] is not None:
        lines.append(f"压力相对滞后拟合 {row['pressure_lag_s']*1000:.2f} ms，局部标准误 {1000*row['pressure_lag_se_s']:.2f} ms")
    lines.append('气压滞后作为额外滤波延迟的等效值，不再累加旧值。')
    if v := row['trigger']:
        lines.extend(['', f"目标 {p['separation']['target_m']:g} m · 标称最高点 {v['nominal_height_m']:.3f} m",
                      f"h₀ = {v['trigger_m']:.7g} m   k = {v['time_gain_m_s']:.7g} m/s   t₀ = {v['time_reference_s']:.7g} s"])
        lines.extend(gain_summary(v))
        lines.extend(x for x in v['preflight_warnings'] if x)
    else:
        lines.append('门限反算未完成，仍可仅应用首飞标定。' + row['trigger_error'])
    lines.extend(['', *row['warnings'], '推力为按已知质量和原曲线形状拟合的等效值。局部标准误未包含模型偏差。',
                  '仅供仿真复核，请另存项目并用独立记录验证。'])
    return '\n'.join(lines)


def export_port_fit(row, folder):
    """Write a self-contained result including both projects, not the source file path."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    outputs = ['fit.json', 'summary.txt', 'residuals.csv', 'thrust.csv', 'fitted.json', 'ascent.json']
    if any((folder/f).exists() for f in outputs):
        raise ProjectError('所选目录已有同名标定文件，请选择新目录，避免覆盖已有结果。')
    detail = {k:v for k,v in row.items() if k not in ('samples','fitted_project')}
    (folder/'fit.json').write_text(json.dumps(detail, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    (folder/'summary.txt').write_text(fit_summary(row)+'\n', encoding='utf-8')
    with (folder/'residuals.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(row['samples'][0]))
        writer.writeheader()
        writer.writerows(row['samples'])
    curve = row['fitted_project']['motor']['curve']
    with (folder/'thrust.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['time_s','thrust_n','remaining_mass_kg'][:len(curve[0])])
        writer.writerows(curve)
    save_project(row['fitted_project'], folder/'fitted.json')
    if row['trigger']:
        save_project(_with_trigger(row['fitted_project'], row['trigger']), folder/'ascent.json')
    return folder
