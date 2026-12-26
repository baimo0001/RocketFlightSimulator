"""Sampling clock, causal filtering and command arbitration on the actual trajectory."""
import csv
import json
import os
from pathlib import Path

import numpy as np
import pytest

from rocket.accelerator import Point
from rocket.dispersion import run_dispersion
from rocket.dispersion_report import export_dispersion
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.pipeline import run_project
from rocket.project import ProjectError, SENSOR_DEFAULTS, load_project, save_project, validate_project
from rocket.report import export_report, summary_text


def example():
    return load_project(Path(__file__).resolve().parents[1] / 'examples' / '上升定高侧面开伞.json')


def fly(p, **env):
    result = integrate_flight(p, build_motor(p), dict(skip_risk=True, record_sensor=True, **env),
                              retain_samples=False)
    assert result['status'] == 'landed'
    events = {row['event']: row['time_s'] for row in result['events']}
    assert len(events) == len(result['events'])
    return result, result['summary'], events


@pytest.mark.parametrize('window,required', [(1, 1), (1, 3), (5, 1), (10, 1), (5, 3)])
def test_frames_are_causal_and_warmed_only_once(window, required):
    p = example()
    p['recovery'].update(sample_hz=50., average_samples=window, confirm_samples=required,
                         sensor_bias_m=.25, filter_delay_s=.035)
    result, s, events = fly(p, sensor_bias_m=-.1)
    frames = result['sensor_samples']
    assert len(frames) == s['recovery_sample_count']
    streak = 0
    for i, frame in enumerate(frames):
        assert frame['time_s'] == pytest.approx(events['liftoff'] + i/50, abs=1.e-10)
        assert frame['measured_m'] == pytest.approx(frame['altitude_m'] + .15)
        assert frame['armed'] == (frame['time_s'] >= max(events['rail_exit'], events['burnout']))
        if i+1 < window:
            assert frame['filtered_m'] is None
        else:
            filtered = sum(x['measured_m'] for x in frames[i+1-window:i+1])/window
            assert frame['filtered_m'] == pytest.approx(filtered, abs=1.e-10)
            streak = streak+1 if frame['armed'] and filtered >= 39. else 0
        assert frame['consecutive'] == streak
        assert streak == required if i == len(frames)-1 else streak < required
    assert frames[-1]['time_s'] == s['recovery_confirmation_time_s'] == events['recovery_threshold_confirmed']
    assert s['recovery_filtered_height_m'] == frames[-1]['filtered_m']
    assert s['recovery_confirmation_altitude_m'] == pytest.approx(frames[-1]['altitude_m'])
    assert events['recovery_trigger_command'] == pytest.approx(frames[-1]['time_s'] + .035)
    assert events['deployment'] == pytest.approx(events['recovery_trigger_command'] + .1)
    assert events['deployment'] < events['apogee']


def test_noise_is_replayable_across_meshes_and_independent_of_output_grid():
    p = example()
    p['recovery'].update(sample_hz=50., average_samples=5, sample_noise_m=.75)
    nominal, s, _ = fly(p)
    assert s['recovery_sample_noise_m'] == 0
    assert all(x['measured_m'] == x['altitude_m'] for x in nominal['sensor_samples'])
    first, values, _ = fly(p, sensor_seed=599)
    assert values['recovery_sample_noise_m'] == .75
    assert first['sensor_samples'] == fly(p, gust_seed=599)[0]['sensor_samples']
    assert first['sensor_samples'] != fly(p, sensor_seed=598)[0]['sensor_samples']
    def noise(trace):
        return [row['measured_m']-row['altitude_m'] for row in trace['sensor_samples']]
    assert np.std(noise(first)) > .3
    methods = ['LSODA', 'DOP853']
    if Point and os.environ.get('NEBULA_PURE_PYTHON') != '1':
        methods.append('fixed-DOP853')
    for method in methods:
        p['solver'].update(method=method, output_step_s=2.)
        result, summary, _ = fly(p, sensor_seed=599, fixed_mesh=method == 'fixed-DOP853')
        assert result['solver_id'] == method
        assert noise(result) == pytest.approx(noise(first), abs=1.e-12)
        assert summary['recovery_trigger_time_s'] == pytest.approx(values['recovery_trigger_time_s'], abs=1.e-9)
        assert summary['peak_height_m'] == pytest.approx(values['peak_height_m'], abs=.001)


def test_first_eligible_frame_can_follow_burnout_by_less_than_a_picosecond():
    p = example()
    _, _, e = fly(p)
    p['recovery'].update(sample_hz=75/(e['burnout']+5.e-13-e['liftoff']), deploy_altitude_m=1.)
    _, s, _ = fly(p)
    assert e['burnout'] <= s['recovery_trigger_time_s'] <= e['burnout']+1.e-12


@pytest.mark.parametrize('mode', ['liftoff_timer', 'ascent_altitude'])
def test_rail_exit_just_before_burnout_cannot_advance_zero_delay_command(mode):
    p = example()
    p['recovery'].update(mode=mode, timer_s=0., deploy_altitude_m=1., delay_s=0.)
    p['launch']['rail_length_m'] = 40.
    reference, _, _ = fly(p)
    at_burnout = next(row['altitude_m'] for row in reference['events'] if row['event'] == 'burnout')
    p['launch']['rail_length_m'] = at_burnout-1.e-8
    _, _, e = fly(p)
    assert e['deployment'] == e['recovery_trigger_command'] >= max(e['rail_exit'], e['burnout'])


def test_no_confirmations_across_unlock_or_after_apogee():
    p = example()
    p['recovery'].update(sample_hz=50., average_samples=10, confirm_samples=3, deploy_altitude_m=1.)
    result, _, events = fly(p)
    frames = result['sensor_samples']
    assert [x['consecutive'] for x in frames[-4:]] == [0, 1, 2, 3]
    assert frames[-4]['filtered_m'] > 1. and not frames[-4]['armed']
    assert events['burnout'] <= events['recovery_trigger_command'] - .04 < events['burnout'] + .02
    p['recovery'].update(deploy_altitude_m=1000., fallback_s=0.)
    result, s, events = fly(p)
    assert s['recovery_trigger_reason'] is None
    assert 'deployment' not in events
    assert 0 <= events['apogee'] - result['sensor_samples'][-1]['time_s'] < .02


@pytest.mark.parametrize('backup,expected', [(2.27, 'fallback_timer'), (2.28, 'ascent_altitude'),
                                             (2.29, 'ascent_altitude')])
def test_first_command_wins_even_when_two_floating_point_deadlines_tie(backup, expected):
    p = example()
    p['recovery'].update(sample_hz=50., average_samples=5, confirm_samples=3, filter_delay_s=.08,
                         fallback_s=backup)
    _, s, events = fly(p)
    assert s['recovery_trigger_reason'] == expected
    assert events['recovery_threshold_confirmed'] == pytest.approx(events['liftoff']+2.2)
    assert s['recovery_trigger_time_s'] == pytest.approx(events['liftoff']+min(backup, 2.28))
    assert events['deployment'] == pytest.approx(s['recovery_trigger_time_s']+.1)


@pytest.mark.parametrize('mode,reason', [('liftoff_timer', 'liftoff_timer'), ('ascent_altitude', 'fallback_timer')])
def test_only_timers_use_liftoff_detection_latency(mode, reason):
    p = example()
    p['recovery'].update(mode=mode, sample_hz=50, deploy_altitude_m=1000., liftoff_delay_s=.075,
                         timer_s=2., fallback_s=2., filter_delay_s=.25)
    _, s, events = fly(p)
    assert s['liftoff_detected_time_s'] == pytest.approx(events['liftoff']+.075)
    assert s['recovery_trigger_time_s'] == pytest.approx(events['liftoff']+2.075)
    assert s['recovery_trigger_reason'] == reason
    assert events['deployment'] == pytest.approx(events['liftoff']+2.175)
    assert s['recovery_confirmation_time_s'] is None


def test_continuous_filter_delay_is_separate_and_can_cross_apogee():
    p = example()
    _, original, _ = fly(p)
    p['recovery'].update(filter_delay_s=3., liftoff_delay_s=.05, fallback_s=0.,
                         sample_noise_m=100., average_samples=100, confirm_samples=50)
    result, s, events = fly(p, sensor_seed=777)
    assert 'sensor_samples' not in result
    assert events['recovery_threshold_confirmed'] == pytest.approx(original['recovery_trigger_time_s'])
    assert events['recovery_trigger_command'] == pytest.approx(original['recovery_trigger_time_s']+3.)
    assert events['apogee'] < events['recovery_trigger_command'] < events['deployment']


@pytest.mark.parametrize('hz', [0., 50.])
def test_landing_during_filter_latency_is_not_a_missed_threshold(hz):
    p = example()
    p['recovery'].update(sample_hz=hz, filter_delay_s=10., fallback_s=0.)
    result, s, events = fly(p)
    assert s['recovery_trigger_time_s'] is None
    assert 'recovery_threshold_confirmed' in events and 'deployment' not in events
    assert '落地前未满足开伞条件。' not in result['warnings']
    assert any('额外滤波延迟尚未结束' in message for message in result['warnings'])


def test_command_or_actuation_beyond_output_horizon_is_not_published():
    p = example()
    p['recovery'].update(sample_hz=50., filter_delay_s=.2)
    _, s, _ = fly(p)
    p['solver']['max_time_s'] = s['recovery_confirmation_time_s']+.05
    f = integrate_flight(p, build_motor(p), retain_samples=False)
    assert f['status'] == 'truncated'
    assert f['summary']['recovery_confirmation_time_s'] == s['recovery_confirmation_time_s']
    assert f['summary']['recovery_trigger_time_s'] is None
    assert f['summary']['deployment_time_s'] is None
    assert 'sensor_samples' not in f


def test_sampled_project_export_and_replay(tmp_path):
    p = example()
    assert all(p['recovery'][key] == v for key, v in SENSOR_DEFAULTS.items())
    p['recovery'].update(sample_hz=50., average_samples=5, sample_noise_m=.5, filter_delay_s=.015,
                         liftoff_delay_s=.025)
    save_project(p, tmp_path/'configured.json')
    result = run_project(load_project(tmp_path/'configured.json'), compare_models=False)
    assert '定高确认' in summary_text(result)
    export_report(result, tmp_path/'flight')
    with (tmp_path/'flight/sensor.csv').open(encoding='utf-8-sig') as stream:
        frames = list(csv.DictReader(stream))
    assert len(frames) == len(result['flight']['sensor_samples'])
    assert frames[3]['filtered_m'] == '' and float(frames[-1]['filtered_m']) >= 39.
    assert 'sensor.csv' in (tmp_path/'flight/report.html').read_text(encoding='utf-8')
    config = dict(p['montecarlo'], workers=1, trials=4, seed=72)
    mc = run_dispersion(p, config)
    heights = [r['peak_height_m'] for r in mc['trials']]
    assert mc['summary']['recovery_stats']['height_std_m'] == pytest.approx(np.std(heights, ddof=1))
    export_dispersion(mc, tmp_path/'scatter')
    with (tmp_path/'scatter/trials.csv').open(encoding='utf-8-sig') as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 4
    assert all(float(r['recovery_sample_noise_m']) == .5 for r in rows)
    assert all(float(r['recovery_filtered_height_m']) >= 39 for r in rows)
    assert all(r['recovery_confirmation_time_s'] for r in rows)
    assert not any('sensor_samples' in r for r in mc['trials'])


def test_legacy_defaults_and_invalid_sampling_inputs(tmp_path):
    p = example()
    for key in SENSOR_DEFAULTS:
        p['recovery'].pop(key)
    path = tmp_path/'original.json'
    path.write_text(json.dumps(p), encoding='utf-8')
    restored = load_project(path)
    assert all(restored['recovery'][k] == v for k, v in SENSOR_DEFAULTS.items())
    for key, invalid in (('average_samples', .5), ('confirm_samples', 0), ('sample_hz', -5),
                         ('sample_hz', 1.e9), ('sample_noise_m', -1), ('filter_delay_s', -.01),
                         ('liftoff_delay_s', -.01), ('confirm_samples', True)):
        p = example()
        p['recovery'][key] = invalid
        with pytest.raises(ProjectError):
            validate_project(p)
