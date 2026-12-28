"""Aggregate parachute-bearing sections without counting the glider as a rocket."""
import math
from statistics import fmean, stdev


def accel_description(r):
    if not r.get('accel_errors_enabled', True):
        return '加速度计传感器误差已关闭'
    zero = '关闭'
    if r.get('accel_pad_zero', True):
        n = r.get('accel_pad_samples', 0)
        zero = f'{n:g} 帧' if n else '理想静态均值'
    return (f"加速度计比例 {r.get('accel_scale_bias_pct', 0.):+g}% ±{r.get('accel_scale_error_pct', 0.):g}%"
            f" · 静态零偏 {r.get('accel_offset_mg', 0.):+g} ±{r.get('accel_offset_error_mg', 0.):g} mg"
            f" · 发射台清零 {zero} · 逐帧噪声 / 残余零偏 σ {r['accel_noise_m_s2']:g} / {r['accel_bias_std_m_s2']:g} m/s²"
            f" · 六面标定 {r.get('accel_cal_scale_pct', 0.):+g}% / {r.get('accel_cal_offset_mg', 0.):+g} mg")


def sampling_description(project):
    r = project.get('recovery', {})
    if r.get('mode') != 'ascent_altitude':
        return ''
    lines = []
    if r.get('sample_hz'):
        lines.append(f"定高采样 {r['sample_hz']:g} Hz · {r['average_samples']:g} 点平均 · 连续 {r['confirm_samples']:g} 帧"
                     f" · 逐帧噪声 σ {r['sample_noise_m']:g} m · 额外滤波 {r['filter_delay_s']*1000:g} ms")
    if r.get('time_gain_m_s'):
        lines.append(f"时间补偿 k = {r['time_gain_m_s']:g} m/s · t₀ = {r['time_reference_s']:g} s")
    if r.get('static_pressure_cp'):
        lines.append(f"静压系数 Cp = {r['static_pressure_cp']:g}")
    if r.get('inertial_weight'):
        lines.append(f"惯性权重 {r['inertial_weight']:g} · 预测 {r['inertial_lead_s']:g} s")
        lines.append(accel_description(r))
        if r.get('inertial_skew_s') or r.get('inertial_skew_std_s'):
            lines.append(f"惯性相对气压延迟 {r['inertial_skew_s']*1000:+g} ms"
                         f" · 飞行间 σ {r['inertial_skew_std_s']*1000:g} ms")
    return ' · '.join(lines)


def altimeter_samples(flight):
    """Common ascent and the single section which reached the higher peak."""
    summary = flight['summary']
    if summary.get('primary_apogee_m', summary['apogee_m']) < summary['apogee_m']:
        sections = list(flight.get('boosters', []))
        if 'upper' in flight:
            sections.append(flight['upper'])
        highest = max(sections, key=lambda s: s.get('apogee_m') or 0.)
        shared = [s for s in flight['samples'] if s['time_s'] < highest['release_time_s']]
        if offset := highest.get('launch_cg_height_m'):
            return shared + [dict(s, altitude_m=s['altitude_m']-offset) for s in highest['samples']]
        return shared + highest['samples']
    return flight['samples']


def _screen(flight, rule):
    assessment = flight['assessment']
    assessment['rules'].append(rule)
    if rule['severity'] in ('fail', 'warning'):
        assessment['launch_flags'].append(rule['id'])
        flight['warnings'].append(rule['message'])
    if rule['severity'] == 'fail':
        assessment.update(safety_pass=False, overall_pass=False)


def attach_metrics(project, flight):
    cfg = project['separation']
    summary = flight['summary']
    upper = flight.get('upper', {})
    deployed = summary['deployment_time_s'] is not None
    peak = summary['apogee_m']
    sections = [flight]
    if deployed and cfg['layout'] == 'split':
        sections.append(upper)
    drift = None
    if all(part.get('status') == 'landed' for part in sections):
        drift = max(math.hypot(part['east_m'], part['north_m']) for part in sections)
    loads = [summary['opening_load_estimate_n'], upper.get('opening_load_estimate_n')]
    load = max((x for x in loads if x is not None), default=None) if deployed else None
    summary.update(peak_height_m=peak, target_error_m=peak-cfg['target_m'],
                   max_drift_m=drift, max_opening_load_n=load)
    if flight.get('boosters'):
        summary['carrier_opening_load_n'] = load
    for name, label in (('line', '伞绳系统'), ('bay', '伞舱')):
        limit = cfg[name+'_limit_n']
        margin = limit - load if limit and load is not None else None
        summary[name+'_margin_n'] = margin
        if margin is not None and margin < 0:
            metric = 'carrier_opening_load_n' if flight.get('boosters') else 'max_opening_load_n'
            _screen(flight, dict(id=name+'_overload', metric=metric, value=load,
                                 threshold=limit, operator='>', category='safety', severity='fail',
                                 message=f'{label}估算开伞冲击超出许用载荷，请复核。'))
    if flight['status'] == 'landed' and not deployed:
        _screen(flight, dict(id='missing_primary', metric='deployment_airspeed_m_s', value=None,
                             category='safety', severity='fail', message='箭体落地前首伞未部署。'))
    for name, label in (('upper', '独立上段'), ('payload', '固定翼载荷')):
        if flight.get(name, {}).get('contact_at_release'):
            _screen(flight, dict(id=name+'_contact_at_release', metric='airtime_s', value=0.,
                                 category='safety', severity='fail',
                                 message=label+'在分离瞬间接触地面，未形成独立飞行段。'))
    if upper.get('status') == 'landed' and not upper.get('contact_at_release'):
        from .launch_rules import evaluate_rules
        for rule in evaluate_rules(upper, project['site_rules']):
            if rule['metric'] in ('landing_speed_m_s','landing_energy_j') and rule['category']=='safety':
                rule.update(id='upper_'+rule['id'], message='独立上段 · '+rule['message'])
                _screen(flight, rule)
    elif deployed and upper and upper.get('status') != 'landed' and flight['status'] == 'landed':
        _screen(flight, dict(id='upper_incomplete', metric='landing_speed_m_s', value=None,
                             category='safety', severity='fail', message='独立上段未取得完整着陆结果。'))


def event_rate(stats, event):
    """Show the observed numerator even when one decimal place would hide a rare event."""
    fraction = stats.get(event + '_fraction')
    if fraction is None:
        return '—'
    count = stats.get(event + '_count')
    total = stats.get('target_count') if event == 'over_3m' else stats.get('count')
    rate = f'{fraction:.3%}' if 0. < fraction < .0001 else f'{fraction:.2%}'
    return rate if count is None or not total else f'{rate}（{count}/{total}）'


def recovery_statistics(rows):
    """Use all numerical trials, including missed triggers. Never invent an impact."""
    cases = [r for r in rows if 'peak_height_m' in r and r.get('status', 'landed') == 'landed'
             and r.get('upper_status') in (None, 'landed', 'not_released')]
    if not cases:
        return None

    def mean(key, transform=float):
        values = [transform(r[key]) for r in cases if r.get(key) is not None]
        return fmean(values) if values else None

    heights = [r['peak_height_m'] for r in cases if r['peak_height_m'] is not None]
    errors = [r['target_error_m'] for r in cases if r.get('target_error_m') is not None]
    over = sum(abs(e) > 3. for e in errors)
    misses = sum(r.get('deployment_time_s') is None for r in cases)
    timers = sum(r.get('recovery_trigger_reason') == 'fallback_timer' for r in cases)
    return dict(count=len(cases), mean_height_m=mean('peak_height_m'),
                height_std_m=stdev(heights) if len(heights) > 1 else None,
                over_3m_count=over, target_count=len(errors),
                over_3m_fraction=over/len(errors) if errors else None,
                mean_error_m=mean('target_error_m', abs), mean_drift_m=mean('max_drift_m'),
                mean_load_n=mean('max_opening_load_n'),
                drift_count=sum(r.get('max_drift_m') is not None for r in cases),
                load_count=sum(r.get('max_opening_load_n') is not None for r in cases),
                miss_count=misses, miss_fraction=misses/len(cases),
                fallback_count=timers, fallback_fraction=timers/len(cases))
