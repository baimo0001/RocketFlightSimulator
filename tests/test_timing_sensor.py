"""Timing compensation, pressure and passive logging at the sensor/flight boundary."""
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.project import ProjectError, load_project, save_project, validate_project
from rocket.recovery_metrics import recovery_statistics
from rocket.trigger_sensor import HeightSensor


def example(**settings):
    project = load_project(Path(__file__).resolve().parents[1]/'examples/时间补偿与静压误差.json')
    project['recovery'].update(settings)
    return project


def run(project, **env):
    flight = integrate_flight(project, build_motor(project), dict(skip_risk=True, record_sensor=True, **env),
                              retain_samples=False)
    assert flight['status'] == 'landed'
    return flight, flight['summary']


@pytest.mark.parametrize('gain', [-4., 0., 10.])
def test_each_frame_has_its_own_level_and_clock(gain):
    p = example(time_gain_m_s=gain, static_pressure_cp=.025, confirm_samples=3)
    flight, s = run(p)
    r = p['recovery']
    count = 0
    for frame in flight['sensor_samples']:
        elapsed = frame['time_s']-s['liftoff_time_s']-r['liftoff_delay_s']
        level = r['deploy_altitude_m'] + gain*(elapsed-r['time_reference_s'])
        assert frame['threshold_m'] == pytest.approx(level)
        assert frame['elapsed_s'] == pytest.approx(elapsed)
        assert frame['measured_m'] == pytest.approx(frame['altitude_m']+frame['pressure_error_m'])
        assert frame['port_pressure_pa'] == pytest.approx(frame['ambient_pressure_pa']+.025*frame['dynamic_pressure_pa'])
        if frame['armed'] and frame['filtered_m'] is not None and frame['filtered_m'] >= level:
            count += 1
        else:
            count = 0
        assert frame['consecutive'] == count
    assert count == 3
    assert s['recovery_elapsed_s'] == pytest.approx(elapsed)
    assert s['recovery_threshold_m'] == pytest.approx(level)
    assert s['recovery_trigger_time_s'] == pytest.approx(frame['time_s']+.015)
    assert s['deployment_time_s'] == pytest.approx(frame['time_s']+.115)


@pytest.mark.parametrize('method', ['LSODA', 'DOP853', 'RK45'])
def test_continuous_time_pressure_root(method):
    p = example(sample_hz=0., static_pressure_cp=.03, sensor_bias_m=.25)
    p['solver']['method'] = method
    f, s = run(p)
    assert 'sensor_samples' not in f
    assert s['recovery_trigger_reason'] == 'ascent_altitude'
    assert s['recovery_pressure_error_m'] < 0
    assert s['recovery_filtered_height_m'] == pytest.approx(s['recovery_threshold_m'], abs=1.e-7)
    assert s['recovery_confirmation_altitude_m']+.25+s['recovery_pressure_error_m'] == pytest.approx(
        p['recovery']['deploy_altitude_m'] + 10.*(s['recovery_elapsed_s']-2.075), abs=1.e-7)


def test_two_crossings_in_one_rising_segment():
    r = example(sample_hz=0., time_gain_m_s=4., liftoff_delay_s=0., time_reference_s=0.)['recovery']
    sensor = HeightSensor(r, 0., .24, {}, False)

    def evaluate(t):
        # Both step ends miss, with the margin positive only on (0.4, 0.6).
        z = np.zeros_like(t)
        return np.array([z, z, 5.*t-t*t, z, z, 5.-2.*t])

    path = SimpleNamespace(t=np.array([0., 1.]), sol=evaluate)
    assert sensor.scan(path, 0.) == pytest.approx(.4)


@pytest.mark.parametrize('hz', [0., 50.])
def test_unlock_requires_detection_for_nonzero_gain_only(hz):
    p = example(sample_hz=hz, deploy_altitude_m=1., liftoff_delay_s=2.1, time_reference_s=0.)
    _, s = run(p)
    assert s['recovery_confirmation_time_s'] == pytest.approx(s['liftoff_detected_time_s'])
    p['recovery']['time_gain_m_s'] = 0.
    _, old = run(p)
    assert old['recovery_confirmation_time_s'] < old['liftoff_detected_time_s']


def test_apogee_logging_does_not_change_trajectory_or_command(tmp_path):
    p = example(mode='apogee', static_pressure_cp=.1, deploy_altitude_m=2.)
    save_project(p, tmp_path/'monitor.json')
    f, s = run(load_project(tmp_path/'monitor.json'))
    p['recovery'].update(sample_hz=0., static_pressure_cp=0., time_gain_m_s=0.)
    old, baseline = run(p)
    assert s == baseline
    assert f['events'] == old['events']
    assert 'sensor_samples' not in old
    rows = f['sensor_samples']
    assert 0 <= s['apogee_time_s']-rows[-1]['time_s'] < .02
    assert max(x['thrust_n'] for x in rows) > 0.
    assert all(np.isfinite(x['vertical_acceleration_m_s2']) and np.isfinite(x['axial_specific_force_m_s2'])
               for x in rows)
    assert min(x['pressure_error_m'] for x in rows) < -1.
    assert 'recovery_trigger_time_s' not in s


def test_backup_and_three_metre_metric_include_missed_deployments():
    _, s = run(example(deploy_altitude_m=1000.))
    assert s['recovery_trigger_reason'] == 'fallback_timer'
    assert 'recovery_threshold_m' not in s
    rows = [dict(target_error_m=e, peak_height_m=50+e) for e in (-3., 3., 3.001, -4.)]
    assert recovery_statistics(rows)['over_3m_fraction'] == .5


@pytest.mark.parametrize('field,value', [('time_reference_s', -.1), ('static_pressure_cp', float('inf')),
                                         ('time_gain_m_s', float('nan')), ('time_gain_m_s', 1.e308)])
def test_invalid_inputs(field, value):
    with pytest.raises(ProjectError):
        validate_project(example(**{field: value}))
