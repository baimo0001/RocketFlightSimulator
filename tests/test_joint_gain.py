"""Independent checks of the paired time-gain fit, including its sampling boundary."""
from copy import deepcopy
import json
import math
from pathlib import Path
from statistics import stdev

import pytest

from rocket.dispersion import project_config, recovery_spread_example, sample_inputs
from rocket.dispersion_profile import profile_trial
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.numerics import with_preset
from rocket.project import ProjectError, load_project
from rocket.recovery_search import _gain_inputs, _gain_metrics, calibrate_time_gain, gain_summary


def example():
    return load_project(Path(__file__).resolve().parents[1]/'examples'/'时间补偿与静压误差.json')


def test_example_changes_only_burn_wind_and_cp():
    spec = example()['montecarlo']['parameters']
    extra = dict(name='thrust_factor', mean=.99, sigma=.02, lower=.8, upper=1.2, distribution='normal')
    original = deepcopy(spec)+[extra]
    new = recovery_spread_example(original)
    assert new == recovery_spread_example(new)
    keep = {s['name']: s for s in new}
    assert len(keep) == len(new)
    assert keep['thrust_factor'] == extra
    assert keep['parachute_factor'] == next(s for s in spec if s['name']=='parachute_factor')
    assert keep['burn_time_factor']['lower'] == .9
    assert keep['static_pressure_cp_offset']['upper'] == .02
    assert keep['wind_speed_m_s']['upper'] == 4.
    assert keep['wind_direction_deg']['upper'] == 360.
    assert original == spec+[extra]


def test_scrambled_training_and_validation_are_separate_and_respect_zero():
    p = example()
    p['montecarlo'].update(seed=2**32-1, sampling='sobol', trials=128, thrust_error_pct=0.)
    cp = next(x for x in p['montecarlo']['parameters'] if x['name']=='static_pressure_cp_offset')
    cp.update(sigma=0., mean=-.01)
    _, train, c = _gain_inputs(p, 'joint')
    validation = sample_inputs(project_config(p))
    assert train == _gain_inputs(p, 'joint')[1]
    assert c['seed'] != p['montecarlo']['seed']
    assert not {x['gust_seed'] for x in train} & {x['gust_seed'] for x in validation}
    assert all(x['thrust_factor']==1. and x['static_pressure_cp_offset']==-.01 for x in train)
    assert len({x['wind_speed_m_s'] for x in train}) == 128
    assert len({x['burn_time_factor'] for x in train}) == 128


def test_loss_counts_strict_tail_and_backup_with_bias():
    errors = [-3., 3., 3.001, -4.]
    metrics = _gain_metrics(errors, 1)
    assert metrics['height_std_m'] == pytest.approx(stdev(errors))
    assert metrics['over_3m_count'] == 2
    assert metrics['fallback_fraction'] == .25
    assert metrics['loss'] == pytest.approx(sum(x*x for x in errors)/36 + .5 + .5)
    assert _gain_metrics([2.]*4, 0)['loss'] > _gain_metrics([0.]*4, 0)['loss']
    with pytest.raises(ProjectError, match='标定方式'):
        calibrate_time_gain(example(), method='unknown')


def test_joint_flight_metrics_match_independent_full_trajectory_replay():
    p = example()
    p['montecarlo'].update(profile_sigma_m_s=.1)
    p['recovery'].update(static_pressure_cp=.04, confirm_samples=2)
    original = deepcopy(p)
    stages = []
    fit = calibrate_time_gain(p, progress=stages.append)
    assert '初筛' in stages[0] and '终选' in stages[-1] and '128' in stages[-1]
    assert p == original
    json.dumps(fit, allow_nan=False)
    assert fit['method']=='joint'
    assert fit['calibration_count']==128
    assert {'thrust_factor','burn_time_factor','wind_speed_m_s','wind_direction_deg',
            'static_pressure_cp_offset','wind_profile','sample_noise_m'} <= set(fit['varied_parameters'])
    assert all(row['count']==128 for row in fit['finalists'])
    assert any(row['time_gain_m_s']==0. for row in fit['finalists'])
    assert fit['metrics']['loss'] <= fit['baseline_metrics']['loss']
    assert '联合标定' in '\n'.join(gain_summary(fit))

    p['recovery'].update(mode='ascent_altitude', deploy_altitude_m=fit['trigger_m'],
                         time_gain_m_s=fit['time_gain_m_s'], time_reference_s=fit['time_reference_s'])
    motor = build_motor(p)
    nominal = integrate_flight(p, motor, dict(skip_risk=True), retain_samples=False)['summary']
    assert nominal['peak_height_m'] == pytest.approx(fit['nominal_height_m'], abs=1e-6)
    assert nominal['recovery_elapsed_s'] == pytest.approx(fit['time_reference_s'], abs=1e-6)
    config = project_config(p)
    config.update(seed=fit['calibration_seed'], sampling='sobol', trials=128, auto_stop=False)
    p = with_preset(p, config['numerical_preset'])
    p['montecarlo'] = config
    p['attitude']['mode'] = config['attitude_mode']
    peaks = []
    timers = 0
    for i, draw in enumerate(sample_inputs(config), 1):
        case, env = profile_trial(p, draw, i)
        flight = integrate_flight(case, motor, dict(env, skip_risk=True), retain_samples=False)
        s = flight['summary']
        assert flight['status']=='landed' and s['deployment_time_s'] is not None
        peaks.append(s['peak_height_m'])
        timers += int(s['recovery_trigger_reason']=='fallback_timer')
    errors = [h-p['separation']['target_m'] for h in peaks]
    assert fit['fallback_count'] == timers == fit['metrics']['fallback_count']
    assert fit['metrics']['height_std_m'] == pytest.approx(stdev(peaks), abs=1e-6)
    assert fit['metrics']['over_3m_count'] == sum(abs(e)>3 for e in errors)
    assert fit['calibrated_rmse_m'] == pytest.approx(math.sqrt(sum(e*e for e in errors)/128), abs=1e-6)


def test_frame_reuse_requires_the_same_first_confirmed_frame_and_never_a_timer():
    from rocket.recovery_search import _GainFrames
    trace = _GainFrames()
    samples = [dict(time_s=i, elapsed_s=i, armed=i>0, filtered_m=h)
               for i,h in enumerate([100., 4., 7., 8., 11.])]
    summary = dict(recovery_trigger_reason='ascent_altitude', recovery_confirmation_time_s=4.,
                   deployment_time_s=4.1, peak_height_m=51.)
    trace.record(dict(summary=summary, sensor_samples=samples))
    policy = dict(deploy_altitude_m=5., time_gain_m_s=1., time_reference_s=0., confirm_samples=2)
    # 7 - 2 = 5 and 8 - 3 = 5. The earlier valid pair at frames 2 and 3 has no cache entry.
    assert trace.lookup(policy) is None
    assert trace.lookup(dict(policy, confirm_samples=3)) == 51.
    assert trace.lookup(dict(policy, deploy_altitude_m=5.1)) is None
    trace.record(dict(summary=dict(summary, recovery_trigger_reason='fallback_timer',
                                   recovery_confirmation_time_s=3.), sensor_samples=samples[:4]))
    assert trace.lookup(policy) is None
    trace.record(dict(summary=dict(summary, recovery_confirmation_time_s=3., peak_height_m=48.),
                      sensor_samples=samples[:4]))
    assert trace.lookup(policy) == 48.
    assert trace.lookup(dict(policy, confirm_samples=3)) == 51.
