"""End-to-end checks of optional recovery diagnostics and fair comparisons."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from rocket.calibration import project_signature
from rocket.dispersion import parameter_preset, project_config, run_dispersion, sample_inputs
from rocket.launch_rules import ascent_profile, default_profile, validate_profile
from rocket.models import build_models
from rocket.pipeline import run_project
from rocket.project import ProjectError, default_project, load_project, save_project
from rocket.recovery_metrics import recovery_statistics
from rocket.recovery_search import optimize


def example(name='双段分离回收'):
    return load_project(Path(__file__).resolve().parents[1]/'examples'/(name+'.json'))


@pytest.mark.parametrize('name, parts', [('上升定高侧面开伞', {'payload'}),
                                         ('起飞定时顶部开伞', set()), ('双段分离回收', {'upper'})])
def test_examples_roundtrip(name, parts, tmp_path):
    p = example(name)
    path = tmp_path/'case.json'
    save_project(p, path)
    assert load_project(path) == p
    result = run_project(p, compare_models=False)
    flight = result['flight']
    assert flight['status'] == 'landed'
    assert {'upper','payload'}.intersection(flight) == parts
    assert all(flight[k]['status'] == 'landed' for k in parts)
    s = flight['summary']
    assert s['recovery_trigger_time_s'] < s['deployment_time_s'] < s['apogee_time_s']
    assert s['peak_height_m'] == pytest.approx(50., abs=.5)
    assert s['target_error_m'] == s['peak_height_m']-50.
    assert s['initial_mass_kg'] == pytest.approx(.427)
    assert s['line_margin_n'] is None
    json.dumps(result, allow_nan=False)


def test_higher_upper_stage_and_load_checks():
    p = example()
    p['separation'].update(split_area_m2=.001, line_limit_n=1., bay_limit_n=1000.)
    p['site_rules']['rules'].append(dict(id='ceiling', category='safety', metric='apogee_m',
                                         severity='fail', operator='>', threshold=55.,
                                         message='高度越界', enabled=True))
    f = run_project(p, compare_models=False)['flight']
    s = f['summary']
    assert s['peak_height_m'] == s['apogee_m'] == f['upper']['apogee_m'] > 55. > s['primary_apogee_m']
    assert s['apogee_time_s'] == f['upper']['apogee_time_s'] > s['primary_apogee_time_s']
    assert 'ceiling' in f['assessment']['launch_flags']
    assert s['max_opening_load_n'] == max(s['opening_load_estimate_n'], f['upper']['opening_load_estimate_n'])
    assert s['line_margin_n'] < 0 < s['bay_margin_n']
    assert not f['assessment']['overall_pass']
    assert 'line_overload' in f['assessment']['launch_flags']
    assert any('伞绳系统' in text for text in f['warnings'])
    assert not any('伞舱估算' in text for text in f['warnings'])


@pytest.mark.parametrize('area, higher', [(.001, 'upper'), (.025, 'primary')])
def test_altimeter_follows_one_section_in_dense_observations_and_calibration(area, higher):
    from rocket.calibration import comparison_metrics
    from rocket.kernel import integrate_flight
    from rocket.motor import build_motor
    from rocket.recovery_metrics import altimeter_samples

    p = example()
    p['separation']['split_area_m2'] = area
    motor = build_motor(p)
    short = integrate_flight(p, motor, ascent_only=True, retain_samples=False)
    base = integrate_flight(p, motor)
    s = base['summary']
    assert short['summary']['apogee_m'] == pytest.approx(s['apogee_m'], abs=1.e-6)
    assert s['apogee_m'] == s[higher+'_apogee_m']
    assert s['apogee_time_s'] == s[higher+'_apogee_time_s']
    samples = altimeter_samples(base)
    assert samples[-1] == (base['upper'] if higher=='upper' else base)['samples'][-1]
    record = dict(samples=samples, measured_apogee_m=s['apogee_m'],
                  measured_apogee_time_s=s['apogee_time_s'])
    flight = integrate_flight(p, motor, observation_times=[v['time_s'] for v in samples])
    assert flight['observed_heights_m'] == pytest.approx([v['altitude_m'] for v in samples], abs=1.e-6)
    metrics = comparison_metrics(flight, record)
    assert metrics['apogee_difference_m'] == metrics['apogee_time_difference_s'] == 0.
    assert metrics['ascent_rmse_m'] < 1.e-6


def test_no_deployment_and_incomplete_flight():
    p = example()
    p['recovery'].update(deploy_altitude_m=500., fallback_s=0.)
    s = run_project(p, compare_models=False)['flight']['summary']
    assert s['max_opening_load_n'] is None
    assert s['peak_height_m'] == s['apogee_m']
    assert recovery_statistics([s])['miss_fraction'] == 1.
    p['solver']['max_time_s'] = 3.
    assert run_project(p, compare_models=False)['flight']['summary']['max_drift_m'] is None


def test_separate_profile_does_not_relax_existing_airspeed_limits():
    profile = validate_profile(ascent_profile())
    assert not any(row['enabled'] for row in profile['rules'] if row['metric']=='deployment_apogee_offset_s')
    def speeds(p):
        return [row['threshold'] for row in p['rules'] if row['metric']=='deployment_airspeed_m_s' and row['enabled']]
    assert speeds(profile) == speeds(default_profile()) != []


@pytest.mark.parametrize('sampling', ['random','sobol'])
def test_recovery_draws_replay_and_modify_only_primary(sampling):
    p = example()
    c = project_config(p, dict(p['montecarlo'], sampling=sampling, trials=8))
    runs = sample_inputs(c)
    assert runs == sample_inputs(c)
    for key in ('sensor_bias_m','inflation_time_offset_s'):
        assert len({row[key] for row in runs}) > 1
    p['recovery']['main']['enabled'] = True
    first, main = build_models(p, {'inflation_time_offset_s':-2.}).recovery.chutes
    assert first.inflation_time_s == 0.
    assert main.inflation_time_s == p['recovery']['main']['inflation_time_s']
    assert p['recovery']['inflation_time_s'] == .5


def test_inversion_replays_dispersion_and_rejects_unreachable_targets():
    p = example('起飞定时顶部开伞')
    before = deepcopy(p)
    progress = []
    rows = optimize(p, [50., 10., 200.], [.12], count=3, seed=71,
                    progress=lambda n, total: progress.append((n, total)))
    assert p == before
    assert progress[0] == (0,9) and progress[-1] == (9,9)
    best = rows[0]
    assert best['target_m'] == 50.
    assert best['nominal_height_m'] == pytest.approx(50.,abs=.01)
    assert 0 < best['trigger_m'] < 50
    assert all(r['trigger_m'] is None and r['reason'] for r in rows[1:])
    p['recovery'].update(mode='ascent_altitude', deploy_altitude_m=best['trigger_m'])
    config = dict(p['montecarlo'], trials=3, workers=1, seed=71)
    result = run_dispersion(p, config)
    assert result['summary']['counts']['failed'] == 0
    for key, value in result['summary']['recovery_stats'].items():
        assert best[key] == pytest.approx(value)
    with pytest.raises(ProjectError, match='取消'):
        optimize(p, [50], [.12], cancel=lambda: True)


@pytest.mark.parametrize('method', ['LSODA', 'fixed-DOP853'])
def test_recovery_search_cancels_outside_native_solver(monkeypatch, method):
    from threading import Event
    from rocket.recovery_search import _flights

    stopped = Event()
    calls = []

    def solve(*args, cancel, **kwargs):
        calls.append(cancel)
        stopped.set()  # The dialog closes while a flight is in progress.
        return {'status': 'apogee'}

    monkeypatch.setattr('rocket.kernel.integrate_flight', solve)
    project = example()
    project['solver']['method'] = method
    fly = _flights(object(), stopped.is_set)
    with pytest.raises(ProjectError, match='已取消'):
        fly(project, ascent_only=True)
    with pytest.raises(ProjectError, match='已取消'):
        fly(project, ascent_only=True)
    assert calls == [None]  # No token inside LSODA, no second integration.


def test_inactive_recovery_controls_do_not_invalidate_older_fits():
    p = default_project()
    signature = project_signature(p)
    p['recovery']['timer_s'] = 42.
    p['separation']['layout'] = 'top'
    assert project_signature(p) == signature
    p['recovery']['mode'] = 'liftoff_timer'
    assert project_signature(p) != signature
    assert {r['name'] for r in parameter_preset(p)} >= {'sensor_bias_m', 'inflation_time_offset_s'}


def test_child_landing_map_and_nearly_collinear_scatter():
    from rocket.dispersion_report import _geographic_features, _map_html, make_figure
    p = example()
    c = dict(p['montecarlo'], trials=3, workers=1, latitude_deg=35., longitude_deg=110.,
             wind_direction_std_deg=0.)
    result = run_dispersion(p, c)
    geo = _geographic_features(result)
    assert sum(f['properties']['kind']=='upper' for f in geo['features']) == 3
    assert '上段' in _map_html(result, geo)
    axis = make_figure(result, 'dispersion_scatter').axes[0]
    width, height = (hi-lo for lo, hi in (axis.get_xlim(), axis.get_ylim()))
    assert min(width, height) >= .5*max(width, height)
    assert any('上段' in text.get_text() for text in axis.get_legend().get_texts())
