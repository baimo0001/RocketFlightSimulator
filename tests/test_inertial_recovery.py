"""Causal IMU and barometer fusion. Replay frames without using plant state."""
from pathlib import Path

import pytest

from rocket.calibration import project_signature
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.project import ProjectError, load_project, save_project, validate_project
from rocket.trigger_sensor import _InertialEstimate


def example(**settings):
    p = load_project(Path(__file__).resolve().parents[1]/'examples/惯性辅助与静压修正.json')
    p['recovery'].update(settings)
    return p


def flight(p, **env):
    return integrate_flight(p, build_motor(p), dict(record_sensor=True, skip_risk=True, **env),
                            retain_samples=False)


def test_integrates_only_present_and_earlier_acceleration():
    estimate = _InertialEstimate(example(inertial_weight=.75, inertial_lead_s=.25)['recovery'], None)
    for t in [2., 2.01, 2.04, 2.09, 2.15]:
        dt = t-2.
        assert estimate.update(t, 4., 12.) == pytest.approx(3.+.75*(2.*dt**2+dt))
        assert estimate.height == pytest.approx(2.*dt**2)
        assert estimate.velocity == pytest.approx(4.*dt)


def test_reconstruct_decision_from_logged_channels_without_true_cp_or_trajectory():
    p = example(confirm_samples=2)
    result = flight(p, sensor_seed=323, static_pressure_cp_offset=-.098)
    frames = result['sensor_samples']
    estimate = _InertialEstimate(p['recovery'], None)
    levels = []
    consecutive = 0
    for row in frames:
        level = estimate.update(row['time_s'], row['imu_acceleration_m_s2'], row['barometric_m'])
        assert level == pytest.approx(row['measured_m'], abs=1e-10)
        levels.append(level)
        if len(levels) >= 5:
            avg = sum(levels[-5:])/5
            assert avg == pytest.approx(row['filtered_m'], abs=1e-10)
            consecutive = consecutive + 1 if row['armed'] and avg >= row['threshold_m'] else 0
        if consecutive == 2:
            assert row is frames[-1]
    assert consecutive == 2
    assert result['summary']['recovery_confirmation_time_s'] == frames[-1]['time_s']


def test_sensor_noise_streams_reproducible_and_independent():
    p = example(deploy_altitude_m=200.)
    a = flight(p, sensor_seed=18)
    assert a['sensor_samples'] == flight(p, sensor_seed=18)['sensor_samples']
    b = flight(example(inertial_weight=0., deploy_altitude_m=200.), sensor_seed=18)
    assert [f['barometric_m'] for f in a['sensor_samples']] == [f['measured_m'] for f in b['sensor_samples']]
    assert a['summary']['recovery_trigger_reason'] == b['summary']['recovery_trigger_reason'] == 'fallback_timer'
    assert a['summary']['peak_height_m'] == b['summary']['peak_height_m']


def test_endpoints_and_disabled_channel():
    p = example(inertial_weight=1.)
    a = flight(p, static_pressure_cp_offset=-.10, sensor_seed=421)
    b = flight(p, static_pressure_cp_offset=.10, sensor_seed=421)
    assert a['summary']['peak_height_m'] == b['summary']['peak_height_m']
    assert a['sensor_samples'][-1]['barometric_m'] != b['sensor_samples'][-1]['barometric_m']
    assert a['sensor_samples'][-1]['measured_m'] == b['sensor_samples'][-1]['measured_m']
    p = example(mode='apogee')
    assert 'imu_acceleration_m_s2' not in flight(p)['sensor_samples'][0]


@pytest.mark.parametrize('field,value', [('inertial_weight', 1.01), ('inertial_weight', -.01),
                                         ('accel_noise_m_s2', -.1), ('accel_bias_std_m_s2', -.1),
                                         ('inertial_lead_s', -.1), ('sample_hz', 0.)])
def test_invalid_sensor_config(field, value):
    with pytest.raises(ProjectError):
        validate_project(example(**{field:value}))


def test_migration_and_signature(tmp_path):
    p = example()
    path = tmp_path/'imu.json'
    save_project(p,path)
    assert load_project(path)['recovery'] == p['recovery']
    assert project_signature(p) == project_signature(example(accel_noise_m_s2=.7, accel_bias_std_m_s2=.2))
    assert project_signature(p) != project_signature(example(inertial_lead_s=.6))
    old = example(inertial_weight=0.)
    assert project_signature(old) == project_signature(example(inertial_weight=0., inertial_lead_s=.9))
    original = flight(old, sensor_seed=97)['sensor_samples']
    for key in ('inertial_weight', 'inertial_lead_s', 'accel_noise_m_s2', 'accel_bias_std_m_s2'):
        del old['recovery'][key]
    save_project(old, path)
    assert original == flight(load_project(path), sensor_seed=97)['sensor_samples']


@pytest.mark.parametrize('lag', [.04, .03, -.04, -.03, 0.])
def test_relative_skew_delays_one_channel_using_only_available_frames(lag):
    p = example(inertial_weight=.6, inertial_lead_s=.2, inertial_skew_s=lag)
    imu = _InertialEstimate(p['recovery'], None)
    # Constant acceleration gives z = t². Fractional lags interpolate the sampled
    # channel, not the quadratic analytic value at an unobserved instant.
    past = []
    for j in range(9):
        t = .02*j
        baro = 3.+5.*t
        prediction = t*t+.4*t
        past.append((baro, prediction))
        level = imu.update(t, 2., baro)
        if t < abs(lag)-1e-12:
            assert level is None
            continue
        steps = int(abs(lag)/.02)
        f = abs(lag)/.02-steps
        channel = int(lag > 0)
        delayed = past[j-steps][channel]
        if f:
            delayed = (1.-f)*delayed + f*past[j-steps-1][channel]
        a, b = (baro, delayed) if lag > 0. else (delayed, prediction)
        assert imu.used_baro == pytest.approx(a)
        assert imu.used_prediction == pytest.approx(b)
        assert level == pytest.approx(.4*a+.6*b)


def test_alignment_does_not_change_other_random_draws_or_count_startup_gaps():
    p = example(deploy_altitude_m=300., inertial_skew_s=.03, inertial_skew_std_s=.01)
    a = flight(p, sensor_seed=601)
    b = flight(example(deploy_altitude_m=300.), sensor_seed=601)
    assert a['summary']['recovery_accel_bias_m_s2'] == b['summary']['recovery_accel_bias_m_s2']
    assert a['summary']['recovery_inertial_skew_s'] != .03
    assert a['summary']['recovery_inertial_skew_s'] == flight(p,sensor_seed=601)['summary']['recovery_inertial_skew_s']
    assert a['summary']['recovery_trigger_reason'] == 'fallback_timer'
    for left, right in zip(a['sensor_samples'], b['sensor_samples'], strict=True):
        for key in ('barometric_m', 'imu_acceleration_m_s2', 'inertial_height_m'):
            assert left[key] == right[key]
    nominal = flight(p)
    assert nominal['summary']['recovery_inertial_skew_s'] == .03
    samples = nominal['sensor_samples']
    assert all(s['measured_m'] is None for s in samples[:2])
    assert samples[2]['measured_m'] is not None
    assert all(s['filtered_m'] is None for s in samples[:6])
    assert samples[6]['filtered_m'] == pytest.approx(sum(r['measured_m'] for r in samples[2:7])/5.)


def test_inertial_skew_validation_inactive_and_active_signatures():
    with pytest.raises(ProjectError):
        validate_project(example(inertial_skew_std_s=-.01))
    assert project_signature(example()) == project_signature(example(inertial_skew_std_s=.02))
    assert project_signature(example()) != project_signature(example(inertial_skew_s=.02))
    assert project_signature(example(inertial_weight=0.)) == project_signature(
        example(inertial_weight=0., inertial_skew_s=.02))
    # The inactive pressure channel cannot delay a purely inertial decision.
    a = flight(example(inertial_weight=1.))
    b = flight(example(inertial_weight=1., inertial_skew_s=-5.))
    assert a['summary']['recovery_trigger_time_s'] == b['summary']['recovery_trigger_time_s']


def test_skew_inverse_replay_and_backup():
    from rocket.recovery_search import optimize
    p = example(inertial_skew_s=.035, confirm_samples=2)
    best, = optimize(p, [50.], [.12], count=1)
    p['recovery']['deploy_altitude_m'] = best['trigger_m']
    result = flight(p)['summary']
    assert result['peak_height_m'] == pytest.approx(best['nominal_height_m'], abs=1.e-6)
    assert result['recovery_trigger_reason'] == 'ascent_altitude'
    assert result['recovery_trigger_time_s']-result['recovery_confirmation_time_s'] == pytest.approx(
        p['recovery']['filter_delay_s'])
    p['recovery']['inertial_skew_s'] = 10.
    backup = flight(p)['summary']
    assert backup['recovery_trigger_reason'] == 'fallback_timer'
    assert backup['recovery_confirmation_time_s'] is None


def test_rare_events_show_real_counts_and_exclude_missing_target():
    from rocket.recovery_metrics import event_rate, recovery_statistics
    rows = [dict(peak_height_m=50., target_error_m=0., deployment_time_s=2.) for _ in range(2001)]
    rows[0].update(target_error_m=3.1, recovery_trigger_reason='fallback_timer')
    rows[1].update(target_error_m=None, deployment_time_s=None)
    stats = recovery_statistics(rows)
    assert event_rate(stats, 'over_3m') == '0.05%（1/2000）'
    assert event_rate(stats, 'fallback') == '0.05%（1/2001）'
    assert event_rate(stats, 'miss') == '0.05%（1/2001）'
    assert event_rate({'over_3m_fraction':.00002}, 'over_3m') == '0.002%'
    assert event_rate({}, 'over_3m') == '—'
