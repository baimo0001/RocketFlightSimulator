"""Short launch diagnostics shared by the preflight dialog and flight reports."""
import math

import numpy as np

from .launch_rules import METRICS, rule_details


_RAIL_METRICS = (
    'rail_exit_speed_m_s', 'launch_thrust_weight_ratio', 'liftoff_thrust_weight_ratio',
    'rail_exit_static_margin_cal', 'rail_exit_alpha_deg', 'rail_exit_wind_speed_m_s',
    'rail_exit_wind_speed_ratio',
)
_PRIORITY_METRICS = set(_RAIL_METRICS) | {
    'minimum_static_margin_cal', 'free_minimum_static_margin_cal',
    'burnout_static_margin_cal', 'boost_axis_tilt_deg',
}


def record_boost_axis(stats, times, values, burnout_time):
    """Record the peak axis tilt at accepted solver nodes and their midpoints."""
    end = np.searchsorted(times, burnout_time, side='right')
    if not end:
        return
    east, north, up = values[6:9, :end]
    # atan2 is independent of axis length and preserves the downward quadrant.
    tilt = np.arctan2(np.hypot(east, north), up)
    i = int(np.argmax(tilt))
    degrees = math.degrees(float(tilt[i]))
    if degrees > stats.get('boost_axis_tilt_deg', -1.):
        stats.update(boost_axis_tilt_deg=degrees, boost_axis_tilt_time_s=float(times[i]))


def _alerts(assessment, metrics):
    rows = [row for row in assessment.get('rules', ())
            if row['category'] in ('safety', 'scope') and row['metric'] in metrics
            and row['severity'] in ('warning', 'fail')]
    return sorted(rows, key=lambda row: row['severity'] != 'fail')


def priority_lines(flight):
    """Report launch warnings before describing the recovery sequence."""
    summary = flight['summary']
    stats = summary.get('phase_metrics', {}).get('free', {})
    if 'recovery_trigger_reason' not in summary and 'peak_height_m' not in summary:
        return []  # Preserve the existing report for conventional recovery.
    assessment = flight.get('assessment') or {}
    alerts = _alerts(assessment, _PRIORITY_METRICS)
    lines = []
    axis_alert = next((row for row in alerts if row['metric'] == 'boost_axis_tilt_deg'), None)
    if alerts:
        lines.append('【需复核】请先检查发射条件，再评估开伞时机。')
        lines.extend(rule_details(row for row in alerts if row is not axis_alert))
    mode = assessment.get('attitude_mode', flight.get('attitude_mode'))
    if mode == 'B' and 'boost_axis_tilt_deg' in stats:
        events = {event['event'] for event in flight.get('events', ())}
        span = '离轨至燃尽' if {'rail_exit', 'burnout'} <= events else '助推段已计算部分'
        line = (f"{span} · 箭轴相对竖直向上最大偏角 {stats['boost_axis_tilt_deg']:.2f}°"
                f"（点火后 {stats['boost_axis_tilt_time_s']:.3f} s）")
        if axis_alert:
            line = '安全 · 提示 · ' + line + ' · ' + axis_alert['message']
        lines.append(line)
    elif mode and mode != 'B':
        lines.append('简化模式未解算助推段姿态动力学，请用 B 档复核。')
    return lines + [''] if lines else []


def rail_check_lines(flight):
    """Short rail-only view without later phases."""
    assessment, summary = flight['assessment'], flight['summary']
    alerts = _alerts(assessment, _PRIORITY_METRICS | {
        'max_mach', 'max_dynamic_pressure_pa', 'max_alpha_all_deg',
    })
    lines = ['场地规则 · ' + assessment['profile_name']]
    if flight['status'] in ('no_liftoff', 'failed_ascent'):
        lines.append('未建立离地上升段，请先核对推力曲线和起飞质量。')
    lines.extend(rule_details(alerts))
    displayed = {row['metric'] for row in alerts}
    for key in _RAIL_METRICS:
        value = summary.get(key)
        if key not in displayed and value is not None:
            label, unit = METRICS[key]
            lines.append(f'{label} {value:.4g} {unit}'.strip())
    if assessment.get('profile_notice'):
        lines.extend(['', assessment['profile_notice']])
    return lines
