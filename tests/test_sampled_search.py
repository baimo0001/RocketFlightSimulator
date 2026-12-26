"""Check the inverse against actual sensor decisions and full dispersion flights."""
from copy import deepcopy
from pathlib import Path

import pytest

from rocket import recovery_search
from rocket.dispersion import run_dispersion
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.preflight import priority_lines
from rocket.project import load_project


def example(name='上升定高侧面开伞'):
    p = load_project(Path(__file__).resolve().parents[1]/'examples'/(name+'.json'))
    p['recovery'].update(sample_hz=50., average_samples=5, confirm_samples=3,
                         filter_delay_s=.03, sample_noise_m=.5)
    return p


def fly(p):
    return integrate_flight(p, build_motor(p), {'skip_risk': True}, retain_samples=False)


def test_thresholds_require_a_new_consecutive_minimum():
    readings = [25., None, 10., 12., 8., 13., 14., 16.]
    samples = [dict(time_s=i, armed=i > 0, filtered_m=h) for i, h in enumerate(readings)]
    # Only the two-frame windows ending at 3 and 6 can give a first hit by 6.
    assert recovery_search._sample_thresholds(samples, 2, 6.) == [5., 11.5]


def test_nearest_reachable_frame_replays_dispersion_with_noise():
    p = example()
    before = deepcopy(p)
    best, low, high = recovery_search.optimize(p, [50., 10., 75.], [.12], count=3, seed=71)
    assert p == before
    assert low['trigger_m'] is high['trigger_m'] is None
    assert low['reason'] and high['reason']
    assert best['target_m'] == 50.
    assert .02 < abs(best['nominal_error_m']) < .2  # Cannot hit this target continuously.

    p['recovery']['deploy_altitude_m'] = best['trigger_m']
    f = fly(p)
    s = f['summary']
    assert best['preflight_warnings'] == priority_lines(f)
    assert best['nominal_height_m'] == pytest.approx(s['peak_height_m'], abs=1.e-6)
    assert best['nominal_error_m'] == pytest.approx(s['peak_height_m']-50.)
    command = best['nominal_trigger_time_s']
    assert command == pytest.approx(s['recovery_confirmation_time_s']+.03)
    assert s['recovery_trigger_reason'] == 'ascent_altitude'
    assert s['recovery_sample_noise_m'] == 0.

    # The ordinary timer independently reproduces the adjacent sample instants.
    lift = next(e['time_s'] for e in f['events'] if e['event'] == 'liftoff')
    for dt in (-.02, .02):
        timer = dict(p['recovery'], mode='liftoff_timer', timer_s=command-lift+dt)
        adjacent = fly(dict(p, recovery=timer))['summary']
        assert abs(best['nominal_error_m']) < abs(adjacent['peak_height_m']-50.)

    result = run_dispersion(p, dict(p['montecarlo'], trials=3, workers=1, seed=71))
    assert result['summary']['counts']['failed'] == 0
    for key, value in result['summary']['recovery_stats'].items():
        assert best[key] == pytest.approx(value)


@pytest.mark.parametrize('hz', [0., 50.])
def test_inverse_respects_filter_and_launch_detection_delays(hz):
    p = example()
    p['recovery'].update(sample_hz=hz, fallback_s=1.9)
    blocked, = recovery_search.optimize(p, [50.], [.12], count=1)
    assert blocked['trigger_m'] is None and blocked['reason']
    p['recovery']['liftoff_delay_s'] = .5
    available, = recovery_search.optimize(p, [50.], [.12], count=1)
    assert available['trigger_m'] is not None
    p['recovery']['deploy_altitude_m'] = available['trigger_m']
    s = fly(p)['summary']
    assert s['recovery_trigger_reason'] == 'ascent_altitude'
    assert s['recovery_trigger_time_s']-s['recovery_confirmation_time_s'] == pytest.approx(.03)
    assert s['peak_height_m'] == pytest.approx(50., abs=.2 if hz else .001)


def test_backup_peak_alone_is_not_an_ascent_solution():
    p = example()
    p['recovery'].update(fallback_s=2.1, deploy_altitude_m=500.)
    s = fly(p)['summary']
    assert s['recovery_trigger_reason'] == 'fallback_timer'
    # The timer expires between consecutive possible filtered commands.
    result, = recovery_search.optimize(p, [s['peak_height_m']], [.12], count=1)
    assert result['trigger_m'] is None and result['reason']


@pytest.mark.parametrize('settings', [dict(confirm_samples=500), dict(sensor_bias_m=-100.),
                                      dict(delay_s=5.), dict(filter_delay_s=5.)])
def test_no_usable_ascent_never_starts_dispersion(settings, monkeypatch):
    p = example()
    p['recovery'].update(settings)
    monkeypatch.setattr(recovery_search, 'sample_inputs', lambda c: pytest.fail('No usable trigger'))
    result, = recovery_search.optimize(p, [50.], [.12], count=2)
    assert result['trigger_m'] is None and result['reason']


def test_only_dispersion_integrates_to_landing_and_upper_peak_counts(monkeypatch):
    p = example('双段分离回收')
    p['separation']['split_area_m2'] = .001
    calls = []
    peaks = []

    def observe(*args, **kwargs):
        calls.append(kwargs['ascent_only'])
        f = integrate_flight(*args, **kwargs)
        if not kwargs['ascent_only']:
            peaks.append(f['summary']['peak_height_m'])
        return f

    monkeypatch.setattr(recovery_search, 'integrate_flight', observe)
    progress = []
    best, nearby, high = recovery_search.optimize(p, [57., 57.001, 75.], [.12], count=3,
                                                  progress=lambda n, total: progress.append((n, total)))
    assert progress[-1] == (9, 9)
    assert calls.count(False) == 3 and calls.count(True) > 0
    assert best['trigger_m'] == nearby['trigger_m']
    assert best['mean_height_m'] == nearby['mean_height_m']
    for row in (best, nearby):
        expected = sum(abs(z-row['target_m']) for z in peaks)/len(peaks)
        assert row['mean_error_m'] == pytest.approx(expected)
    assert high['trigger_m'] is None
    p['recovery']['deploy_altitude_m'] = best['trigger_m']
    f = fly(p)
    assert best['nominal_height_m'] == pytest.approx(f['upper']['apogee_m'], abs=1.e-6)
    assert f['upper']['apogee_m'] > f['summary']['primary_apogee_m']


@pytest.mark.parametrize('hz', [0., 50.])
def test_upper_impulse_can_push_peak_above_both_endpoint_heights(hz):
    p = example('双段分离回收')
    p['recovery'].update(sample_hz=hz, fallback_s=0.)
    p['separation']['split_area_m2'] = .001
    best, high = recovery_search.optimize(p, [61.8, 62.], [.12], count=1)
    assert high['trigger_m'] is None
    assert best['target_m'] == 61.8
    p['recovery']['deploy_altitude_m'] = best['trigger_m']
    assert fly(p)['summary']['peak_height_m'] == pytest.approx(61.8, abs=.01)
