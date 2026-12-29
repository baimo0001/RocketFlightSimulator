"""Burn duration and port-pressure uncertainties must leave paired inputs intact."""
from copy import deepcopy
import csv
from math import sqrt
from pathlib import Path

import numpy as np
import pytest

from rocket.burn_duration import apply_burn_duration
from rocket.dispersion import parameter_preset, run_dispersion, sample_inputs, validate_config
from rocket.kernel import integrate_flight
from rocket.mass import MassModel
from rocket.motor import build_motor, trapezoid
from rocket.project import ProjectError, default_project, load_project


def example():
    return load_project(Path(__file__).resolve().parents[1] / 'examples' / '采样滤波与定高反算.json')


@pytest.mark.parametrize('kind', ['proportional', 'explicit', 'computed'])
@pytest.mark.parametrize('factor', [.9, 1.1])
def test_motor_retiming_preserves_impulse_and_mass_history(kind, factor):
    project = default_project()
    if kind == 'computed':
        project['motor']['mode'] = 'computed'
    elif kind == 'explicit':
        # A trailing zero-thrust interval must not extend the burnout lock.
        project['motor']['curve'] = [[0., 0., .025], [.5, 14., .019], [1.4, 0., 0.], [1.6, 0., 0.]]
    original = build_motor(project)
    times, forces = original.time.copy(), original.thrust.copy()
    env = dict(burn_time_factor=factor, thrust_factor=1.03)
    scaled, remaining_env = apply_burn_duration(original, env)
    assert env['burn_time_factor'] == factor
    assert remaining_env == dict(thrust_factor=1.03)
    assert apply_burn_duration(scaled, remaining_env)[0] is scaled
    assert apply_burn_duration(original, dict(burn_time_factor=1.))[0] is original
    np.testing.assert_array_equal(original.time, times)
    np.testing.assert_array_equal(original.thrust, forces)
    assert scaled.burnout_time == pytest.approx(original.burnout_time * factor)
    assert scaled.effective_burn_time == pytest.approx(original.effective_burn_time * factor)
    assert trapezoid(scaled.thrust, scaled.time) == pytest.approx(original.total_impulse_ns)
    assert scaled.total_impulse_ns == original.total_impulse_ns
    if original.pressure is not None:
        np.testing.assert_allclose(scaled.pressure * factor, original.pressure)
    old_mass, new_mass = MassModel(project, original), MassModel(project, scaled)
    for t in np.linspace(.01, .99, 17) * original.burnout_time:
        thrust, fuel, _ = original.at(t)
        assert scaled.at(t * factor)[:2] == pytest.approx((thrust / factor, fuel))
        old, new = old_mass.at(t), new_mass.at(t * factor)
        assert new[:3] == pytest.approx(old[:3])
        assert new.mass_flow_kg_s == pytest.approx(old.mass_flow_kg_s / factor)


@pytest.mark.parametrize('invalid', [True, None, '1', 0., .499, 2.01, float('nan'), float('inf')])
def test_invalid_duration_rejected(invalid):
    with pytest.raises(ProjectError, match='燃时倍率'):
        apply_burn_duration(None, dict(burn_time_factor=invalid))


def test_early_timer_waits_for_the_trial_burnout():
    project = example()
    project['recovery'].update(mode='liftoff_timer', timer_s=.01)
    motor = build_motor(project)
    for factor in (.9, 1., 1.1):
        trial = integrate_flight(project, motor, dict(skip_risk=True, burn_time_factor=factor),
                                 retain_samples=False)
        summary = trial['summary']
        assert summary['recovery_trigger_reason'] == 'liftoff_timer'
        assert summary['recovery_trigger_time_s'] == pytest.approx(motor.burnout_time * factor)


@pytest.mark.parametrize('factor', [.9, 1.1])
def test_trial_matches_manual_curve_and_pressure_adjustments(factor):
    project = example()
    project['recovery']['static_pressure_cp'] = -.01
    motor = build_motor(project)
    env = dict(skip_risk=True, thrust_factor=1.03)
    actual = integrate_flight(project, motor, dict(env, burn_time_factor=factor,
                              static_pressure_cp_offset=.06), retain_samples=False)
    manual = deepcopy(project)
    manual['motor']['curve'] = [[t*factor, force/factor, *other]
                                for t, force, *other in manual['motor']['curve']]
    manual['recovery']['static_pressure_cp'] = .05
    expected = integrate_flight(manual, build_motor(manual), env, retain_samples=False)
    burnout = next(e['time_s'] for e in actual['events'] if e['event'] == 'burnout')
    assert burnout == pytest.approx(motor.burnout_time * factor)
    assert actual['summary']['recovery_pressure_error_m'] < 0.
    for key in ('launch_thrust_weight_ratio', 'rail_exit_speed_m_s', 'peak_height_m',
                'recovery_trigger_time_s', 'recovery_pressure_error_m'):
        assert actual['summary'][key] == pytest.approx(expected['summary'][key], abs=1.e-7)


def extra_specs():
    presets = {r['name']: r for r in parameter_preset(example())}
    burn = presets['burn_time_factor']
    cp = presets['static_pressure_cp_offset']
    assert burn['sigma'] == cp['sigma'] == 0.
    assert burn['mean'] == 1. and cp['mean'] == 0.
    assert (cp['lower'], cp['upper']) == (-2., 2.)
    return [dict(burn, distribution='uniform', sigma=.1/sqrt(3)), dict(cp, sigma=.06)]


@pytest.mark.parametrize('method', ['random', 'sobol'])
@pytest.mark.parametrize('with_sensor', [False, True])
def test_new_columns_are_optional_and_preserve_other_draws(method, with_sensor):
    base = example()['montecarlo']['parameters'] if with_sensor else []
    burn, cp = extra_specs()
    config = dict(trials=64, seed=20261006, sampling=method, damping_uncertainty=True)

    def draw(*specs):
        return sample_inputs(dict(config, parameters=[*base, *specs]))

    old, fuel, port, both = draw(), draw(burn), draw(cp), draw(burn, cp)
    assert both == draw(cp, burn)
    wind = dict(name='wind_speed_m_s', distribution='uniform', mean=2., sigma=2./sqrt(3),
                lower=0., upper=4.)
    windy = draw(burn, wind)
    for still, breezy in zip(fuel, windy, strict=True):
        assert all(still[k] == breezy[k] for k in still
                   if k not in ('wind_speed_m_s', 'wind_east_m_s', 'wind_north_m_s'))
    assert len({r['burn_time_factor'] for r in both}) == len(both)
    assert len({r['static_pressure_cp_offset'] for r in both}) == len(both)
    for original, duration, pressure, combined in zip(old, fuel, port, both, strict=True):
        assert .9 <= duration['burn_time_factor'] <= 1.1
        assert combined == {**original, 'burn_time_factor': duration['burn_time_factor'],
                            'static_pressure_cp_offset': pressure['static_pressure_cp_offset']}
    for invalid in (dict(burn, lower=0.), dict(cp, upper=2.1), dict(cp, lower=-2.1)):
        with pytest.raises(ProjectError):
            validate_config(dict(parameters=[invalid]))


def test_trial_inputs_export_and_repeat_across_workers(tmp_path):
    from rocket.dispersion_report import export_dispersion

    project = example()
    config = dict(project['montecarlo'], trials=4, workers=1, auto_stop=False)
    config['parameters'] = [*config['parameters'], *extra_specs()]
    result = run_dispersion(project, config)
    parallel = run_dispersion(project, dict(config, workers=2))
    assert result['trials'] == parallel['trials']
    assert all(r['status'] == 'landed' for r in result['trials'])
    assert all(r['recovery_pressure_error_m'] * r['inputs']['static_pressure_cp_offset'] < 0.
               for r in result['trials'])
    export_dispersion(result, tmp_path)
    with (tmp_path / 'trials.csv').open(encoding='utf-8-sig', newline='') as stream:
        records = list(csv.DictReader(stream))
    assert len(records) == 4
    for row, record in zip(result['trials'], records, strict=True):
        for key in ('burn_time_factor', 'static_pressure_cp_offset'):
            assert float(record[key]) == pytest.approx(row['inputs'][key])
