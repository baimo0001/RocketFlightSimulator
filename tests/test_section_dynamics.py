"""End-to-end checks of rigid handoff, concurrent thrust and recovery clocks."""
from pathlib import Path

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from rocket.pipeline import run_project
from rocket.project import ProjectError, load_project, validate_project
from rocket.section_model import Body, split_state

DEMO = Path(__file__).resolve().parents[1]/'examples'/'山谷三级与分段回收.json'


def _project():
    p = load_project(DEMO)
    p.pop('variants', None)
    # The last 100 ms of motor 1 are a linear decay from 13 N to zero.
    p['boosters'][0].update(separation_time_s=.65, separation_delay_s=0.,
                            ignition_delay_s=.02, separation_speed_m_s=.25,
                            recovery_trigger='separation', recovery_delay_s=.01,
                            dry_cg_m=.08, propellant_cg_m=.13)
    p['boosters'][1].update(recovery_trigger='apogee', recovery_delay_s=.08)
    p['separation']['ejection_speed_m_s'] = .25
    return p


@pytest.fixture(scope='module')
def flight():
    return run_project(_project(), compare_models=False)['flight']


def _at(track, t):
    row = min(track['samples'], key=lambda r: abs(r['time_s']-t))
    assert row['time_s'] == pytest.approx(t, abs=1.e-10)
    return row


def test_each_detached_section_integrates_its_own_attitude(flight):
    checks = flight['separation_checks']
    assert [c['section'] for c in checks] == ['booster_1', 'booster_2', 'upper+payload']
    for check in checks:
        for metric in ('mass_error_kg', 'cg_error_m', 'linear_error_kg_m_s', 'angular_error_kg_m2_s'):
            assert 0. <= check[metric] < 1.e-9
    for track in (*flight['boosters'], flight['upper'], flight['payload']):
        assert track['status'] == 'landed' and track['degrees_of_freedom'] == 6
        assert track['nfev'] > 0
        rows = track['samples']
        q = np.asarray([[row[f'q{k}'] for k in 'xyzw'] for row in rows])
        np.testing.assert_allclose(np.linalg.norm(q, axis=1), 1., atol=1.e-12, rtol=0.)
        # q and -q describe the same attitude. Check physical rotation.
        assert np.min(np.abs(q @ q[0])) < .999
        parent = _at(flight, track['release_time_s'])
        np.testing.assert_allclose(q[0], [parent[f'q{k}'] for k in 'xyzw'], atol=1.e-10)
        assert any(abs(row[f'torque_{k}_nm']) > 1.e-10 for row in rows for k in 'xyz')
    at = flight['upper']['release_time_s']+.5
    poses = [min(tr['samples'], key=lambda r: abs(r['time_s']-at))
             for tr in (flight['upper'], flight['payload'])]
    assert abs(sum(poses[0][f'q{k}']*poses[1][f'q{k}'] for k in 'xyzw')) < .999


def test_overlapping_burns_have_separate_mass_and_impulse_accounts(flight):
    child, second = flight['boosters']
    stage, next_stage, final = flight['stage_history']
    assert next_stage['ignition_time_s'] == pytest.approx(.67)
    assert final['ignition_time_s'] == pytest.approx(1.64)
    assert stage['separation_time_s'] < next_stage['ignition_time_s'] < stage['burnout_time_s']
    assert stage['total_impulse_ns'] == pytest.approx(9.875)
    assert stage['detached_impulse_ns'] == pytest.approx(.5*13.*.10)
    assert stage['attached_impulse_ns'] == pytest.approx(9.875-.65)
    assert stage['delivered_impulse_ns'] == pytest.approx(9.875)
    assert next_stage['detached_impulse_ns'] == final['detached_impulse_ns'] == 0.
    assert child['release_mass_kg'] == pytest.approx(.044+.012*.65/9.875)
    assert child['mass_kg'] == pytest.approx(.044)
    assert child['deployment_time_s'] == child['burnout_time_s'] == pytest.approx(.75)
    assert second['deployment_time_s'] == pytest.approx(second['apogee_time_s']+.08)
    live, main = _at(child, .70), _at(flight, .70)
    assert live['thrust_n'] == pytest.approx(6.5)
    assert live['recovery_cda_m2'] == 0.
    assert live['remaining_propellant_kg'] == pytest.approx(.012*.5*6.5*.05/9.875)
    assert main['thrust_n'] == pytest.approx(18.*.03/.05)
    # Only the ignited second motor and untouched final motor remain on the carrier.
    spent = .012*.5*main['thrust_n']*.03/9.875
    assert main['remaining_propellant_kg'] == pytest.approx(.012-spent+.025)
    assert _at(child, .75)['remaining_propellant_kg'] == pytest.approx(0., abs=1.e-12)
    assert not any(e['event'] == 'stage_1_burnout' for e in flight['events'])
    assert [e['event'] for e in child['events']].count('burnout') == 1


def test_cutoff_during_overlap_does_not_predict_future_events():
    p = _project()
    p['solver']['max_time_s'] = .70
    f = run_project(p, compare_models=False)['flight']
    first, second = f['boosters']
    assert first['status'] == f['status'] == 'truncated'
    assert second['status'] == 'not_released'
    assert first['end_time_s'] == pytest.approx(.70)
    assert first['burnout_time_s'] is first['deployment_time_s'] is first['landing_time_s'] is None
    assert first['landing_energy_j'] is first['east_m'] is first['north_m'] is None
    assert all(e['time_s'] <= .70 for track in (f, first) for e in track['events'])
    stage, next_stage, final = f['stage_history']
    assert stage['burnout_time_s'] is next_stage['burnout_time_s'] is final['ignition_time_s'] is None
    assert stage['detached_impulse_ns'] == pytest.approx(.5*(13.+6.5)*.05)
    assert next_stage['delivered_impulse_ns'] == pytest.approx(.5*.03*10.8)
    assert final['delivered_impulse_ns'] == 0.


@pytest.mark.parametrize('early', [True, False])
def test_pad_failure_at_scheduled_drop_keeps_all_unreleased_mass(early):
    p = _project()
    first = p['boosters'][0]
    first['curve'] = [[0., 0.], [.3, .05], [1., 0.]]
    if not early:
        del first['separation_time_s']
    f = run_project(p, compare_models=False)['flight']
    assert f['status'] == 'no_liftoff'
    assert all(part['status'] == 'not_released' for part in f['boosters'])
    assert f['separation_checks'] == []
    assert f['stage_history'][1]['ignition_time_s'] is None
    start, end = f['samples'][0], f['samples'][-1]
    assert end['stage'] == 1
    assert end['time_s'] == (.65 if early else 1.)
    # The remaining triangle under this thrust curve is 0.35 s by 0.025 N.
    unused = .35*.025/.05 if early else 0.
    assert end['mass_kg'] == pytest.approx(start['mass_kg']-.012*(1.-unused), abs=1.e-12)
    assert end['thrust_n'] == pytest.approx(.025 if early else 0., abs=1.e-12)


def test_side_ejection_balances_spin_and_orbital_angular_momentum():
    # Construct an asymmetric assembly whose two pieces have different CGs.
    retained = Body(2., .5, (.12, .15, .04))
    child = Body(1., .2, (.03, .04, .01))
    parent = Body(3., .4, (.21, .25, .05))
    rot = Rotation.from_euler('xyz', [23., 41., -12.], degrees=True)
    q = np.roll(rot.as_quat(), 1)
    pre = np.r_[1., -4., 100., -3., 4., 25., q, 1.5, -.6, .8]
    kick = rot.apply([.8, 0., 0.])
    states, _ = split_state(1., pre, parent, retained, {'payload': child}, {'payload': kick})
    assert np.linalg.norm(states['primary'][10:]-pre[10:]) > .1
    linear, angular = np.zeros(3), np.zeros(3)
    for name, body in [('primary', retained), ('payload', child)]:
        state = states[name]
        dr = state[:3]-pre[:3]
        dp = body.mass*state[3:6]
        linear += dp
        angular += np.cross(dr, dp) + rot.apply(body.inertia*state[10:])
    np.testing.assert_allclose(linear, parent.mass*pre[3:6], atol=1.e-11, rtol=0.)
    np.testing.assert_allclose(angular, rot.apply(parent.inertia*pre[10:]), atol=1.e-11, rtol=0.)


@pytest.mark.parametrize('change', [
    dict(separation_delay_s=.1), dict(separation_time_s=.75), dict(dry_cg_m=.19),
    dict(recovery_trigger='invalid'), dict(detached=dict(attachment_fraction=1.1)),
])
def test_invalid_handoff_configuration_fails_before_launch(change):
    p = _project()
    p['boosters'][0].update(change)
    with pytest.raises(ProjectError):
        validate_project(p)
