"""Verify timing calibration against independently replayed project trajectories."""
from copy import deepcopy
import json
import math
from pathlib import Path

import pytest

from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.project import ProjectError, load_project, save_project
from rocket.recovery_search import _frame_intervals, _thrust_factors, calibrate_time_gain, optimize


def example():
    return load_project(Path(__file__).resolve().parents[1]/'examples'/'时间补偿与静压误差.json')


def fly(p, factor=1.):
    return integrate_flight(p, build_motor(p), dict(skip_risk=True, thrust_factor=factor),
                            retain_samples=False)['summary']


def test_each_frame_uses_its_own_time_correction():
    # The effective heights are 5, 8, 6, 5, 9, 9. The final deadline excludes the last frame.
    records = [dict(time_s=i, armed=True, filtered_m=z, compensation_m=2.*i)
               for i, z in enumerate((5., 10., 10., 11., 17., 19.))]
    assert list(_frame_intervals(records, 2, 4.)) == [(1, 2.5), (2, 5.5)]


@pytest.mark.parametrize('hz,cp,k', [(0., .1, 10.), (50., -.1, 10.), (50., .1, -5.), (0., .1, 0.)])
def test_corrected_inverse_replays_in_full_flight(hz, cp, k):
    p = example()
    p['recovery'].update(sample_hz=hz, static_pressure_cp=cp, time_gain_m_s=k, confirm_samples=3)
    before = deepcopy(p)
    best, = optimize(p, [50.], [.12], count=1)
    assert p == before
    assert best['trigger_m'] is not None
    p['recovery']['deploy_altitude_m'] = best['trigger_m']
    summary = fly(p)
    assert summary['recovery_trigger_reason'] == 'ascent_altitude'
    assert summary['peak_height_m'] == pytest.approx(best['nominal_height_m'], abs=1.e-6)
    assert summary['peak_height_m'] == pytest.approx(50., abs=.2 if hz else 1.e-4)
    assert summary['recovery_threshold_m'] == pytest.approx(
        best['trigger_m'] + k*(summary['recovery_elapsed_s']-p['recovery']['time_reference_s']))


@pytest.mark.parametrize('hz', [0., 50.])
def test_thrust_only_calibration_preserves_user_inputs_and_replays_reported_errors(hz, tmp_path):
    p = example()
    # Exercise user edits to the vehicle, layout, target, sampling and actuator settings.
    p['body']['parts'][-1]['mass_kg'] += .005
    p['separation'].update(layout='top', target_m=49., payload_mass_kg=0.)
    p['recovery'].update(sample_hz=hz, mode='liftoff_timer', time_gain_m_s=1., delay_s=.12,
                         time_reference_s=5., confirm_samples=3, static_pressure_cp=.02)
    before = deepcopy(p)
    row = calibrate_time_gain(p, method="thrust")
    assert p == before
    json.dumps(row, allow_nan=False)
    assert row['preflight_warnings']
    assert row['calibrated_rmse_m'] < .6 * row['baseline_rmse_m']
    assert row['time_gain_m_s'] > 0.
    assert len(row['thrust_factors']) == 9
    p['recovery'].update(mode='ascent_altitude', time_gain_m_s=row['time_gain_m_s'],
                         time_reference_s=row['time_reference_s'], deploy_altitude_m=row['trigger_m'])
    path = tmp_path/'fit.json'
    save_project(p, path)
    p = load_project(path)
    nominal = fly(p)
    assert nominal['peak_height_m'] == pytest.approx(row['nominal_height_m'], abs=1.e-5)
    assert nominal['peak_height_m'] == pytest.approx(49., abs=.2 if hz else 1.e-4)
    assert nominal['recovery_elapsed_s'] == pytest.approx(row['time_reference_s'], abs=1.e-5)
    trials = [fly(p, k) for k in row['thrust_factors']]
    assert all(s['deployment_time_s'] is not None for s in trials)
    assert sum(s['recovery_trigger_reason'] == 'fallback_timer' for s in trials) == row['fallback_count']
    rmse = math.sqrt(sum((s['peak_height_m']-49.)**2 for s in trials)/len(trials))
    assert rmse == pytest.approx(row['calibrated_rmse_m'], abs=1.e-5)


def test_calibration_uses_project_distribution_and_respects_cancel():
    p = example()
    p['montecarlo']['thrust_error_pct'] = 0.
    with pytest.raises(ProjectError, match='推力散差为零'):
        calibrate_time_gain(p, method='thrust')
    p['montecarlo']['parameters'].append(dict(name='thrust_factor', distribution='normal',
        mean=.99, sigma=.03, lower=.975, upper=1.01))
    factors = _thrust_factors(p)
    assert .975 < min(factors) < max(factors) < 1.01
    with pytest.raises(ProjectError, match='取消'):
        calibrate_time_gain(p, cancel=lambda: True)
    p['separation']['target_m'] = 1000.
    with pytest.raises(ProjectError, match='可达上限'):
        calibrate_time_gain(p)


@pytest.mark.parametrize('hz', [0., 50.])
def test_large_gain_cannot_substitute_backup_for_valid_inverse(hz):
    p = example()
    p['recovery'].update(sample_hz=hz, time_gain_m_s=100., time_reference_s=1.5)
    best, = optimize(p, [50.], [.12], count=1)
    assert best['trigger_m'] is None and best['reason']


def test_continuous_inverse_does_not_lose_last_fraction_of_probe_step():
    p = example()
    r = p['recovery']
    r.update(sample_hz=0., static_pressure_cp=.1)
    summary = fly(p)
    r['fallback_s'] = summary['recovery_elapsed_s'] + r['filter_delay_s'] + .0001
    best, = optimize(p, [summary['peak_height_m']], [r['area_m2']], count=1)
    assert best['trigger_m'] == pytest.approx(r['deploy_altitude_m'], abs=1.e-5)
    assert best['nominal_height_m'] == pytest.approx(summary['peak_height_m'], abs=1.e-5)
