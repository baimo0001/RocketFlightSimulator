"""Reconstruct a synthetic first flight from just its two instrument channels."""
import csv
from copy import deepcopy
import json
from pathlib import Path

import numpy as np
import pytest

from rocket.atmosphere import G0
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.port_fit import apply_port_fit, calibrate_port
from rocket.port_log import read_port_log
from rocket.project import ProjectError, load_project, save_project


def first_flight():
    project = load_project(Path(__file__).resolve().parents[1]/'examples'/'时间补偿与静压误差.json')
    project['recovery'].update(mode='apogee', time_gain_m_s=0., time_reference_s=0.)
    return project


def instruments(project, path, *, cp, gain=1., stretch=1., lag=0., offset=0., noise=False, vertical=False):
    """Resample a dense trajectory onto an independent logger clock, with pre-launch data."""
    actual = deepcopy(project)
    actual['motor']['curve'] = [[t*stretch, f*gain] for t, f in actual['motor']['curve']]
    actual['recovery'].update(sample_hz=800., static_pressure_cp=0., filter_delay_s=0.)
    motor = build_motor(actual)
    flight = integrate_flight(actual, motor, dict(skip_risk=True, record_sensor=True), retain_samples=False)
    sensor = flight['sensor_samples']

    def column(name):
        return np.array([s[name] for s in sensor])

    ignition = .47
    times = column('time_s') + ignition
    apex = flight['summary']['apogee_time_s'] + ignition
    t = np.arange(0., apex, .01)
    pressure = np.interp(t-lag, times, column('ambient_pressure_pa') + cp*column('dynamic_pressure_pa'))
    pressure += offset
    channel = 'vertical_acceleration_m_s2' if vertical else 'axial_specific_force_m_s2'
    accel = np.interp(t, times, column(channel))
    if noise:
        rng = np.random.default_rng(9041)
        pressure += rng.normal(0., 3., len(t))
        accel += rng.normal(0., .08, len(t))
    # Deliberately omit measured heights, reference pressure, thrust, velocity and q.
    with path.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream)
        if vertical:
            writer.writerow(['time_s', 'pressure_pa', channel])
            writer.writerows(zip(t, pressure, accel, strict=True))
        else:
            writer.writerow(['time_ms', 'pressure_hpa', 'axial_specific_force_g'])
            writer.writerows(zip(t*1000., pressure/100., accel/G0, strict=True))
    return dict(ignition=ignition, liftoff=times[0], liftoff_detected=times[0]+.031,
                apogee=apex, command=apex, deployment=apex+.115, inflated=apex+.485)


def test_recover_from_noisy_record_and_replay_recalculated_command(tmp_path):
    p = first_flight()
    p['body']['parts'][1]['mass_kg'] += .006
    p['separation']['layout'] = 'top'
    path = tmp_path/'首飞.csv'
    events = instruments(p, path, cp=.08, gain=1.04, stretch=1.025, lag=.06, offset=300., noise=True)
    log = read_port_log(path, events=events)
    original, recorded = deepcopy(p), deepcopy(log)
    fit = calibrate_port(p, log)
    assert p == original and log == recorded
    assert fit['thrust_factor'] == pytest.approx(1.04, abs=.009)
    assert fit['burn_time_factor'] == pytest.approx(1.025, abs=.008)
    assert fit['total_impulse_ns'] == pytest.approx(build_motor(p).total_impulse_ns*1.04*1.025, rel=.008)
    assert fit['static_pressure_cp'] == pytest.approx(.08, abs=.018)
    assert fit['pressure_lag_s'] == pytest.approx(.06, abs=.025)
    assert fit['pressure_offset_pa'] == pytest.approx(300., abs=6.)
    for key, expected in [('delay_s', .115), ('inflation_time_s', .37), ('liftoff_delay_s', .031)]:
        assert fit['delays'][key] == pytest.approx(expected)
    assert fit['trigger'], fit['trigger_error']
    update = apply_port_fit(p, fit, include_trigger=True)
    assert p == original
    assert update['separation'] == p['separation'] and update['body'] == p['body']
    assert update['recovery']['sample_hz'] == p['recovery']['sample_hz']
    assert update['recovery']['mode'] == 'ascent_altitude'
    assert update['recovery']['time_gain_m_s'] > 0.
    assert update['recovery']['static_pressure_cp'] == pytest.approx(fit['static_pressure_cp'])
    assert build_motor(update).total_impulse_ns == pytest.approx(fit['total_impulse_ns'], rel=1.e-7)
    save_project(update, tmp_path/'applied.json')
    restored = load_project(tmp_path/'applied.json')
    result = integrate_flight(restored, build_motor(restored))
    assert result['status'] == 'landed' and result['payload']['status'] == 'landed'
    s = result['summary']
    assert s['recovery_trigger_reason'] == 'ascent_altitude'
    assert s['peak_height_m'] == pytest.approx(fit['trigger']['nominal_height_m'], abs=1.e-5)
    assert s['peak_height_m'] == pytest.approx(p['separation']['target_m'], abs=.25)
    json.dumps(fit, allow_nan=False)


def test_unobserved_hardware_delays_are_not_fabricated(tmp_path):
    p = first_flight()
    p['recovery'].update(liftoff_delay_s=.042, delay_s=.123, inflation_time_s=.41)
    p['separation']['target_m'] = 1000.
    path = tmp_path/'vertical.csv'
    instruments(p, path, cp=-.06, vertical=True)
    fit = calibrate_port(p, read_port_log(path))
    assert fit['static_pressure_cp'] == pytest.approx(-.06, abs=.01)
    assert fit['trigger'] is None and fit['trigger_error']
    assert fit['warnings']
    restored = apply_port_fit(p, fit, include_trigger=False)
    assert restored['recovery']['mode'] == 'apogee'
    for key in ('liftoff_delay_s', 'delay_s', 'inflation_time_s'):
        assert key not in fit['delays']
        assert restored['recovery'][key] == p['recovery'][key]
    with pytest.raises(ProjectError):
        apply_port_fit(p, fit, include_trigger=True)
