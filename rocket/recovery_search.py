"""Invert the nominal peak, then replay identical dispersion draws for each design."""
from bisect import bisect_left
from collections import deque
import math
from types import SimpleNamespace

import numpy as np
from scipy.optimize import brentq, minimize_scalar

from .cancellable import integrate_flight
from .dispersion import draw_parameter, merged_parameters, project_config, sample_inputs
from .dispersion_profile import profile_trial
from .motor import build_motor
from .numerics import with_preset
from .preflight import priority_lines
from .project import ACCEL_DEFAULTS, ProjectError, validate_project, without_source_fields
from .recovery_metrics import accel_description, recovery_statistics


def _values(values, label):
    unique = list(dict.fromkeys(values))
    if not unique or any(isinstance(v, bool) or not isinstance(v, (int, float))
                         or not math.isfinite(v) or v <= 0 for v in unique):
        raise ProjectError(label + '需要有限正数')
    return unique


def _unreachable(target, area, reason):
    return dict(target_m=target, area_m2=area, trigger_m=None, reason=reason,
                nominal_height_m=None, nominal_error_m=None, nominal_trigger_time_s=None,
                preflight_warnings=[],
                mean_height_m=None, mean_error_m=None, mean_drift_m=None,
                mean_load_n=None, miss_fraction=None)


def _applied(height):
    return float(f'{height:.10g}')  # identical to SearchWindow.apply


def _frame_intervals(samples, confirm, cutoff):
    """Yield the confirmation time and a stable h0 for each attainable frame."""
    window = deque()
    previous = None
    run = 0
    for i, sample in enumerate(samples):
        if sample['time_s'] > cutoff + 1.e-9:
            break
        height = sample['filtered_m']
        if not sample['armed'] or height is None:
            run = 0
            window.clear()
            continue
        # Compare every frame to its own moving threshold, including the
        # earlier frames of a consecutive confirmation window.
        height -= sample.get('compensation_m', 0.)
        run += 1
        # All N consecutive measurements must meet the threshold. Only a
        # new record window minimum adds a possible first confirmation time.
        while window and window[0][0] <= i-confirm:
            window.popleft()
        while window and window[-1][1] >= height:
            window.pop()
        window.append((i, height))
        bound = window[0][1]
        if run >= confirm and bound >= 0 and (previous is None or bound > previous):
            # Stay away from both decision boundaries on GUI/JSON round-trip.
            yield sample['time_s'], ((previous or 0.) + bound)*.5
            previous = bound


def _sample_thresholds(samples, confirm, cutoff):
    """One stable threshold per attainable confirmation frame, in linear time."""
    return [height for _, height in _frame_intervals(samples, confirm, cutoff)]


def _trigger_domain(project, motor, fly):
    """Bound the inverse by the unmodified ascent, unlock and backup timer."""
    r = project['recovery']
    bare = dict(project, separation=dict(project['separation'], enabled=False),
                recovery=dict(r, mode='none', main=dict(r['main'], enabled=False)))
    flight = fly(bare, ascent_only=True)
    ceiling = flight['summary']['apogee_m']
    events = {e['event']: e['time_s'] for e in flight['events']}
    armed = max(events['rail_exit'], motor.burnout_time)
    deadline = events['apogee'] - r['delay_s']
    if r['fallback_s']:
        timer = events['liftoff'] + r['liftoff_delay_s'] + r['fallback_s']
        deadline = min(deadline, max(timer, armed))
    cutoff = deadline - r['filter_delay_s']
    if cutoff < armed - 1.e-9:
        return ceiling, []
    corrected = bool(r.get('time_gain_m_s') or r.get('static_pressure_cp'))
    if r['sample_hz'] or corrected:
        # A single unbiased-by-trigger trace covers all areas and targets.
        probe = dict(bare, recovery=dict(bare['recovery'], mode='ascent_altitude',
                                         fallback_s=0., deploy_altitude_m=max(0., ceiling+r['sensor_bias_m'])+1.))
        trace = fly(probe, dict(record_sensor=True, probe_sensor=True), ascent_only=True)
        samples = trace['sensor_samples']
        if r['sample_hz']:
            return ceiling, _sample_thresholds(samples, int(r['confirm_samples']), cutoff)
        # The effective reading can already be decreasing well before the
        # ballistic apex. This probe bounds the continuous search only; all
        # solutions are evaluated with the actual continuous event.
        if r['time_gain_m_s']:
            armed = max(armed, events['liftoff'] + r['liftoff_delay_s'])
        if cutoff < armed - 1.e-9:
            return ceiling, []
        times = [s['time_s'] for s in samples]
        levels = [s['filtered_m']-s['compensation_m'] for s in samples]
        # Both unlock and the backup can lie between probe samples. Include
        # their interpolated levels so the last 5 ms are not silently lost.
        high = max(np.interp([armed, cutoff], times, levels))
        high = max(high, max((h for t, h in zip(times, levels, strict=True)
                              if armed <= t <= cutoff), default=-math.inf))
        return ceiling, [0., max(0., high-1.e-6)] if high >= 0 else []
    # The interpolant is from free flight, before any deployment modifies it.
    # Stay just inside the deadline to avoid a numerical tie at the peak.
    at = max(armed, cutoff-1.e-5)
    heights = fly(bare, ascent_only=True, observation_times=[armed, at])['observed_heights_m']
    return ceiling, [max(0., z + r['sensor_bias_m'] - 1.e-6) for z in heights]


def _valid_ascent(summary):
    return (summary.get('recovery_trigger_reason') == 'ascent_altitude'
            and summary['deployment_time_s'] is not None)


def _highest_peak(choices, end, sampled, peak):
    """A forward separation impulse can make the upper peak turn down near apogee."""
    low, high = choices[0], choices[end-1]
    if low == high:
        return high
    if sampled:
        if peak(choices[end-2]) <= peak(high):
            return high
        i = bisect_left(range(end-1), True,
                        key=lambda k: peak(choices[k]) >= peak(choices[k+1]))
        return choices[i]
    if peak(high-(high-low)*1.e-4) <= peak(high):
        return high
    result = minimize_scalar(lambda h: -peak(h), bounds=(low, high), method='bounded',
                             options={'xatol': 1.e-5})
    return max((low, result.x, high), key=peak)


def _nearest_frame(choices, end, turn, target, peak):
    """Compare adjacent levels on each available branch of the sampled response."""
    pivot = bisect_left(choices, turn, hi=end)
    i = bisect_left(choices, target, hi=pivot+1, key=peak)
    candidates = choices[max(i-1, 0):min(i+1, pivot+1)]
    if pivot < end-1:
        j = bisect_left(choices, -target, lo=pivot, hi=end, key=lambda h: -peak(h))
        candidates += choices[max(j-1, pivot):min(j+1, end)]
    return min(candidates, key=lambda h: abs(peak(h)-target))


def _solve_trigger(target, ceiling, choices, sampled, nominal, split_impulse):
    if not choices or not _valid_ascent(nominal(choices[0])):
        return None, '没有可用的上升开伞时刻，请检查采样、解锁、延迟与兜底时间'

    def peak(h):
        return nominal(h)['peak_height_m']

    end = len(choices)
    if sampled and not _valid_ascent(nominal(choices[-1])):
        # A timer at the same instant can win the last command.
        end = bisect_left(choices, True, key=lambda h: not _valid_ascent(nominal(h)))
    low, high = choices[0], choices[end-1]
    first, last = peak(low), peak(high)
    if target < min(first, last) - 1.e-5:
        return None, f'可达下限约 {min(first, last):.2f} m'
    turn = _highest_peak(choices, end, sampled, peak) if split_impulse and target >= last else high
    if target > peak(turn) + 1.e-5:
        return None, f'可达上限约 {peak(turn):.2f} m（无伞 {ceiling:.2f} m）'
    if sampled:
        trigger = _nearest_frame(choices, end, turn, target, peak)
    elif first < target < peak(turn):
        trigger = brentq(lambda h: peak(h)-target, low, turn, xtol=1.e-5)
    elif last < target < peak(turn):
        trigger = brentq(lambda h: peak(h)-target, turn, high, xtol=1.e-5)
    else:
        trigger = min((low, turn, high), key=lambda h: abs(peak(h)-target))
    trigger = _applied(trigger)
    if not _valid_ascent(nominal(trigger)) or (not sampled and abs(peak(trigger)-target) > .02):
        return None, '未找到满足目标的上升触发点，请检查传感器偏差与兜底时间'
    return trigger, None


def _compare(case, inputs, rows, fly, advance):
    # Several nearby targets can select exactly the same frame and threshold.
    # Their trajectories are identical. Only the target-dependent error changes.
    trials = []
    metrics = ('peak_height_m', 'target_error_m', 'max_drift_m', 'max_opening_load_n',
               'deployment_time_s', 'recovery_trigger_reason')
    for index, env in enumerate(inputs, 1):
        sampled, params = profile_trial(case, env, index)
        summary = fly(sampled, params)['summary']
        trials.append({key: summary[key] for key in metrics})
        advance(1)
    for i, row in enumerate(rows):
        if i:
            for trial in trials:
                trial['target_error_m'] = trial['peak_height_m'] - row['target_m']
            advance(len(inputs))
        row.update(recovery_statistics(trials))


def _ascent_project(project):
    validate_project(project)
    p = without_source_fields(project)
    if not p['separation']['enabled']:
        raise ProjectError('请启用分离回收')
    if p['recovery']['mode'] != 'ascent_altitude':
        p['recovery']['mode'] = 'ascent_altitude'
        validate_project(p)  # The search may enable sampling on a timer-only project.
    return p


def _flights(motor, cancel):
    stop = SimpleNamespace(is_set=cancel) if cancel else None

    def fly(case, env=None, ascent_only=False, observation_times=None):
        if cancel and cancel():
            raise ProjectError('计算已取消')
        # Mass loss and recoil stay in the carrier model. Only the independent
        # glider trajectory after release is absent from the search statistics.
        environment = dict(env or {}, skip_risk=True, skip_payload_trajectory=True)
        flight = integrate_flight(case, motor, environment, cancel=stop, retain_samples=False,
                                  ascent_only=ascent_only, observation_times=observation_times)
        upper = flight.get('upper', {})
        complete = upper.get('status') in (None, 'landed', 'not_released')
        if ascent_only:
            complete = complete or upper.get('apogee_time_s') is not None
        if flight['status'] not in ('apogee', 'landed') or not complete:
            raise ProjectError('轨迹未完成，请检查起飞条件、模型范围或仿真时长。')
        return flight
    return fly


def _split_impulse(sep):
    return sep['layout'] == 'split' and sep['ejection_speed_m_s'] > 0 and not sep['payload_mass_kg']


def _thrust_factors(project):
    """Midpoints of nine equal-probability bins of the project's bounded distribution."""
    specs = merged_parameters(project_config(project))
    spec = next(row for row in specs if row['name'] == 'thrust_factor')
    if not spec['sigma']:
        raise ProjectError('推力散差为零，请先在落点散布中设置推力误差或总冲倍率分布。')
    return draw_parameter(spec, None, 9, unit=(np.arange(9)+.5)/9).tolist()


def _anchor(project, motor, cancel):
    """Find the nominal fixed threshold and preserve its confirmation instant."""
    fly = _flights(motor, cancel)
    ceiling, choices = _trigger_domain(project, motor, fly)
    r, sep = project['recovery'], project['separation']
    cache = {}

    def nominal(level):
        level = _applied(level)
        if level not in cache:
            case = dict(project, recovery=dict(r, deploy_altitude_m=level))
            cache[level] = fly(case, ascent_only=True)
        return cache[level]['summary']

    h0, reason = _solve_trigger(sep['target_m'], ceiling, choices, r['sample_hz'],
                                nominal, _split_impulse(sep))
    if reason:
        raise ProjectError(reason)
    project['recovery']['deploy_altitude_m'] = h0
    if r['sample_hz']:
        return fly(project, dict(record_sensor=True), ascent_only=True)
    return cache[h0]


def _anchor_level(flight, recovery, gain, reference):
    """Re-center the allowed h0 interval when the slope changes the first qualifying window."""
    if not gain or not recovery['sample_hz']:
        return recovery['deploy_altitude_m']
    frames = (dict(s, compensation_m=gain*(s['elapsed_s']-reference),
                   armed=s['armed'] and s['elapsed_s'] >= -1.e-12)
              for s in flight['sensor_samples'])
    end = flight['summary']['recovery_confirmation_time_s']
    for time, height in _frame_intervals(frames, int(recovery['confirm_samples']), end):
        if abs(time-end) < 1.e-9:
            return _applied(height)
    return None


def _gain_inputs(project, method):
    """Give every candidate the same inputs, separate from the project's validation stream."""
    if method == 'thrust':
        return project, [dict(thrust_factor=f) for f in _thrust_factors(project)], None
    if method != 'joint':
        raise ProjectError('未知的时间补偿标定方式')
    config = project_config(project)
    # Use a separate scrambled net even when the user subsequently validates with Sobol.
    config.update(seed=config['seed'] ^ 0x4741494E, sampling='sobol', trials=128, auto_stop=False)
    sampled = with_preset(dict(project, montecarlo=config), config['numerical_preset'])
    sampled['attitude'] = dict(sampled['attitude'], mode=config['attitude_mode'])
    return sampled, sample_inputs(config), config


def _gain_metrics(errors, fallback):
    """The squared target error includes both spread and systematic bias."""
    n = len(errors)
    mse = math.fsum(e*e for e in errors)/n
    mean = math.fsum(errors)/n
    over = sum(abs(e) > 3. for e in errors)
    return dict(count=n, bias_m=mean, height_std_m=math.sqrt(math.fsum((e-mean)**2 for e in errors)/(n-1)),
                rmse_m=math.sqrt(mse), over_3m_count=over, over_3m_fraction=over/n,
                fallback_count=fallback, fallback_fraction=fallback/n,
                loss=mse/9. + (over + 2*fallback)/n)


class _GainFrames:
    """Exact reuse within one draw. Positive gains share the same pre-command flight and clock."""

    def __init__(self):
        self.frames = []
        self.peaks = {}

    def lookup(self, recovery):
        h, k, ref = (recovery[key] for key in ('deploy_altitude_m', 'time_gain_m_s', 'time_reference_s'))
        need = recovery['confirm_samples']
        streak = 0
        for i, (elapsed, height) in enumerate(self.frames):
            streak = streak+1 if height is not None and height >= h+k*(elapsed-ref) else 0
            if streak >= need:
                # Never assume the nearest frame has the same peak.
                return self.peaks.get(i)
        return None

    def record(self, flight):
        summary = flight['summary']
        frames = flight.get('sensor_samples')
        if not frames or not _valid_ascent(summary):
            return
        if abs(frames[-1]['time_s']-summary['recovery_confirmation_time_s']) > 1.e-9:
            return
        if len(frames) > len(self.frames):
            self.frames = [(f['elapsed_s'], f['filtered_m'] if f['armed'] else None) for f in frames]
        self.peaks[len(frames)-1] = summary['peak_height_m']


def calibrate_time_gain(project, *, cancel=None, method='joint', progress=None):
    """Fit a nominally anchored gain to paired flights. 'thrust' replays the former 9-point fit."""
    p = _ascent_project(project)
    if cancel and cancel():
        raise ProjectError('计算已取消')
    r = p['recovery']
    r.update(time_gain_m_s=0., time_reference_s=0.)
    sampled, inputs, config = _gain_inputs(p, method)
    motor = build_motor(p)
    target = p['separation']['target_m']
    anchor = _anchor(p, motor, cancel)
    summary = anchor['summary']
    t = summary['recovery_confirmation_time_s']
    detected = summary['liftoff_detected_time_s']
    if detected is None or t <= detected:
        raise ProjectError('标称定高确认早于起飞检测或与其重合，请复核检测延迟。')
    reference = _applied(t-detected)
    speed = next(e['velocity_m_s'] for e in anchor['events']
                 if e['event'] in ('recovery_threshold_confirmed', 'recovery_trigger_command'))
    fly = _flights(motor, cancel)
    cases, rejected = {}, set()
    # Bound the optional cache for very high rate projects. Continuous roots, zero gain
    # (different arming) and timers always use the actual integrator.
    cache_frames = config and 0 < r['sample_hz']*p['solver']['max_time_s'] <= 20000
    traces = [_GainFrames() for _ in inputs] if cache_frames else None

    def evaluate(gain, count):
        gain = _applied(gain)
        if gain in rejected:
            return
        if gain not in cases:
            h0 = _anchor_level(anchor, r, gain, reference)
            if h0 is None:
                rejected.add(gain)
                return
            recovery = dict(r, time_gain_m_s=gain, time_reference_s=reference, deploy_altitude_m=h0)
            base = fly(dict(p, recovery=recovery), ascent_only=True) if gain else anchor
            nominal = base['summary']
            if not _valid_ascent(nominal) or abs(nominal['recovery_confirmation_time_s']-t) > 1.e-5:
                rejected.add(gain)
                return
            cases[gain] = dict(trigger_m=h0, time_reference_s=reference, time_gain_m_s=gain,
                               nominal_height_m=nominal['peak_height_m'], preflight_warnings=priority_lines(base),
                               errors=[], fallback_count=0)
        row = cases[gain]
        case = dict(sampled, recovery=dict(r, time_gain_m_s=gain, time_reference_s=reference,
                                           deploy_altitude_m=row['trigger_m']))
        # Expand a shared prefix without ever comparing scores from unequal sample sizes.
        for i in range(len(row['errors']), count):
            if cancel and cancel():
                raise ProjectError('计算已取消')
            trace = traces[i] if traces and gain else None
            if trace is not None:
                peak = trace.lookup(case['recovery'])
                if peak is not None:
                    row['errors'].append(peak-target)
                    continue
            trial_project, env = profile_trial(case, inputs[i], i+1) if config else (case, inputs[i])
            flight = fly(trial_project, dict(env, record_sensor=True) if trace else env, ascent_only=True)
            if trace is not None:
                trace.record(flight)
            trial = flight['summary']
            pending = config and trial.get('recovery_confirmation_time_s') is not None
            if trial['deployment_time_s'] is None and (r['fallback_s'] or pending):
                trial = fly(trial_project, env)['summary']
            if trial['deployment_time_s'] is None:
                rejected.add(gain)
                del cases[gain]
                return
            row['errors'].append(trial['peak_height_m']-target)
            row['fallback_count'] += int(trial['recovery_trigger_reason'] == 'fallback_timer')
        row['metrics'] = _gain_metrics(row['errors'], row['fallback_count'])

    def rank(count):
        if 0. not in cases:
            raise ProjectError('散布样本中固定门限存在未开伞情况，请先检查目标和定时兜底。')
        metric = 'loss' if config else 'rmse_m'
        return sorted((g for g, row in cases.items() if len(row['errors']) == count),
                      key=lambda g: (cases[g]['metrics'][metric], cases[g]['fallback_count'], g))

    def screen(gains, count, stage):
        for i, gain in enumerate(gains, 1):
            if progress:
                progress(f'时间补偿{stage} · 候选 {i} / {len(gains)} · 每组 {count} 个标定样本')
            evaluate(gain, count)
            if not gain:
                rank(count)  # Fail promptly if even the zero-gain reference missed a deployment.

    # A sampled response has plateaus. Screen on a nested prefix, then expand the
    # best candidates and the zero-gain reference on exactly the same draws.
    n = len(inputs)
    first = 32 if config else n
    divisions = 8 if config else 10
    step = speed/divisions
    screen([i*step for i in range(divisions)], first, '初筛')
    center = rank(first)[0]
    neighbors = [center+i*step/4 for i in (-3, -2, -1, 1, 2, 3)]
    screen([k for k in neighbors if 0. < k < speed], first, '局部细化')
    if config:
        for current, count, keep in ((first, 64, 3), (64, n, 2)):
            contenders = [g for g in rank(current) if g][:keep]
            screen([0., *contenders], count, '复核' if count < n else '终选')
    if cancel and cancel():
        raise ProjectError('计算已取消')
    finalists = rank(n)
    best = cases[finalists[0]]
    baseline = cases[0.]['metrics']
    row = {k: v for k, v in best.items() if k != 'errors'}
    row.update(method=method, baseline_metrics=baseline, baseline_rmse_m=baseline['rmse_m'],
               calibrated_rmse_m=best['metrics']['rmse_m'], calibration_count=n)
    if not config:
        row['thrust_factors'] = [env['thrust_factor'] for env in inputs]
    else:
        varied = [s['name'] for s in merged_parameters(config) if s['sigma']]
        if config['profile_sigma_m_s']:
            varied.append('wind_profile')
        if r['sample_hz'] and r['sample_noise_m']:
            varied.append('sample_noise_m')
        if r.get('inertial_weight'):
            row['inertial'] = {name: r[name] for name in (
                'inertial_weight', 'inertial_lead_s', 'accel_noise_m_s2', 'accel_bias_std_m_s2',
                'inertial_skew_s', 'inertial_skew_std_s', *ACCEL_DEFAULTS)}
            if r['inertial_skew_std_s']:
                varied.append('inertial_skew_std_s')
            if r['accel_errors_enabled']:
                varied.extend(name for name in ('accel_noise_m_s2', 'accel_bias_std_m_s2',
                                                'accel_scale_error_pct', 'accel_offset_error_mg') if r[name])
                if r['accel_pad_zero'] and r['accel_pad_samples'] and r['accel_noise_m_s2']:
                    varied.append('accel_pad_samples')
        row.update(calibration_seed=config['seed'], sampling=config['sampling'], varied_parameters=varied,
                   finalists=[dict(time_gain_m_s=g, trigger_m=cases[g]['trigger_m'], **cases[g]['metrics'])
                              for g in finalists])
    return row


def gain_summary(row):
    """Describe training results only. Older exported fits have just the thrust points."""
    if row.get('method') != 'joint':
        factors = row.get('thrust_factors', ())
        if not factors:
            return []
        return [f"仅推力变化 · 标定样本 RMSE {row['baseline_rmse_m']:.3f} → {row['calibrated_rmse_m']:.3f} m",
                f"推力倍率 {min(factors):.3g}–{max(factors):.3g}  ·  定时兜底 {row['fallback_count']} / {len(factors)} 次"]
    varied = set(row['varied_parameters'])
    groups = [('推力', {'thrust_factor'}), ('燃时', {'burn_time_factor'}),
              ('风', {'wind_speed_m_s', 'wind_direction_deg', 'wind_profile', 'wind_shear_exponent', 'gust_fraction'}),
              ('静压', {'static_pressure_cp_offset'})]
    factors = ' · '.join(label+('抽样' if varied & keys else '固定') for label, keys in groups)
    if imu := row.get('inertial'):
        factors += (f"\n惯性权重 {imu['inertial_weight']:g} · 速度预测 {imu['inertial_lead_s']:g} s"
                    f"\n{accel_description(imu)}")
        if imu.get('inertial_skew_s') or imu.get('inertial_skew_std_s'):
            factors += (f"\n惯性相对气压延迟 {imu['inertial_skew_s']*1000:+g} ms"
                        f" · 飞行间 σ {imu['inertial_skew_std_s']*1000:g} ms")
    a, b = row['baseline_metrics'], row['metrics']
    return [f"联合标定 {b['count']} 次 · 种子 {row['calibration_seed']} · 固定门限 → 所选补偿",
            factors,
            f"最高点标准差 {a['height_std_m']:.3f} → {b['height_std_m']:.3f} m　"
            f"RMSE {a['rmse_m']:.3f} → {b['rmse_m']:.3f} m",
            f"偏差超过 3 m  {a['over_3m_fraction']:.1%} → {b['over_3m_fraction']:.1%}　"
            f"定时兜底 {a['fallback_count']} → {b['fallback_count']} / {b['count']} 次"]


def optimize(project, targets, areas, *, count=10, seed=42, cancel=None, progress=None):
    """Use a common sample set. Missed triggers stay in the measured height error."""
    p = _ascent_project(project)
    targets, areas = _values(targets, '目标高度'), _values(areas, '首伞面积')
    config = project_config(p, dict(p['montecarlo'], trials=count, seed=seed, auto_stop=False))
    total = len(targets)*len(areas)*config['trials']
    completed = 0

    def check():
        if cancel and cancel():
            raise ProjectError('计算已取消')

    def advance(n):
        nonlocal completed
        completed += n
        if progress:
            progress(completed, total)

    check()
    advance(0)
    motor = build_motor(p)
    inputs = None
    fly = _flights(motor, cancel)

    ceiling, choices = _trigger_domain(p, motor, fly)
    sep = p['separation']
    split_impulse = _split_impulse(sep)
    rows = []
    for area in areas:
        recovery = dict(p['recovery'], area_m2=area)
        cache = {}
        groups = {}

        def nominal(trigger, cache=cache, recovery=recovery):
            trigger = _applied(trigger)
            if trigger not in cache:
                # The upper section continues to its own peak. No landing or
                # complete glider descent is needed for this nominal residual.
                case = dict(p, recovery=dict(recovery, deploy_altitude_m=trigger))
                cache[trigger] = fly(case, ascent_only=True)
            return cache[trigger]['summary']

        for target in targets:
            check()
            trigger, reason = _solve_trigger(target, ceiling, choices, recovery['sample_hz'],
                                             nominal, split_impulse)
            if reason:
                rows.append(_unreachable(target, area, reason))
                advance(config['trials'])
                continue

            identified = nominal(trigger)
            row = dict(target_m=target, area_m2=area, trigger_m=trigger, reason=None,
                       preflight_warnings=priority_lines(cache[trigger]),
                       nominal_height_m=identified['peak_height_m'],
                       nominal_error_m=identified['peak_height_m']-target,
                       nominal_trigger_time_s=identified['recovery_trigger_time_s'])
            rows.append(row)
            groups.setdefault(trigger, []).append(row)
        for trigger, group in groups.items():
            if inputs is None:
                inputs = sample_inputs(config)
            case = with_preset(dict(p, montecarlo=config,
                                    separation=dict(sep, target_m=group[0]['target_m']),
                                    recovery=dict(recovery, deploy_altitude_m=trigger)),
                               config['numerical_preset'])
            case['attitude'] = dict(case['attitude'], mode=config['attitude_mode'])
            _compare(case, inputs, group, fly, advance)
    check()
    return sorted(rows, key=lambda row: math.inf if row['trigger_m'] is None else row['mean_error_m'])
