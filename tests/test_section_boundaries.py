"""Coincident events and loss of upward velocity during powered flight."""
from copy import deepcopy
import math
from pathlib import Path

import pytest

from rocket.flight import simulate
from rocket.motor import build_motor
from rocket.project import load_project
from rocket.stages import Stack


def project():
    p = load_project(Path(__file__).resolve().parents[1]/'examples'/'山谷三级与分段回收.json')
    p.pop('variants', None)
    p['solver'].update(max_time_s=15., output_step_s=.05)
    return p


def flight(p, **options):
    return simulate(p, build_motor(p), **options)


@pytest.mark.parametrize('trigger', ['apogee', 'none'])
def test_released_motor_can_climb_again_before_its_apogee(trigger):
    p = project()
    p['boosters'][0].update(separation_time_s=.40, separation_delay_s=0.,
                            separation_speed_m_s=18., recovery_trigger=trigger)
    child = flight(p)['boosters'][0]
    assert child['samples'][0]['velocity_m_s'] < 0.
    assert any(r['velocity_m_s'] > 0. for r in child['samples'])
    top = max(child['samples'], key=lambda r: r['altitude_m'])
    assert child['apogee_time_s'] == top['time_s'] > child['burnout_time_s']
    assert child['apogee_m'] == pytest.approx(top['altitude_m'])
    assert child['deployment_time_s'] == (top['time_s'] if trigger == 'apogee' else None)
    quick = flight(p, ascent_only=True)['boosters'][0]
    assert quick['status'] == 'apogee'
    assert quick['apogee_m'] == pytest.approx(child['apogee_m'])
    assert quick['apogee_time_s'] == pytest.approx(child['apogee_time_s'])


@pytest.mark.parametrize('split', [False, True])
def test_last_stage_thrust_ramp_does_not_latch_a_transient_maximum(split):
    p = project()
    p['wind']['speed_m_s'] = 0.
    p['boosters'][1]['ignition_delay_s'] = 3.755
    p['recovery'].update(mode='apogee', delay_s=0.)
    p['separation']['enabled'] = split
    f = flight(p)
    events = [e for e in f['events'] if e['event'] == 'apogee']
    assert len(events) == 1
    t = events[0]['time_s']
    assert t > f['stage_history'][-1]['burnout_time_s']
    assert f['summary']['deployment_time_s'] == t
    assert all(row['thrust_n'] == 0. for row in f['samples'] if row['recovery_cda_m2'] > 0.)
    if split:
        for name in ('payload', 'upper'):
            assert f[name]['release_time_s'] == t
            assert f[name]['end_time_s'] > t
    quick = flight(p, ascent_only=True)
    assert quick['summary']['apogee_m'] == pytest.approx(f['summary']['primary_apogee_m'])
    assert quick['summary']['apogee_time_s'] == pytest.approx(t)


@pytest.mark.parametrize('stop', [.75-5.e-11, 3.44-5.e-11, 3.44-5.e-10])
def test_horizon_does_not_round_forward_to_burnout(stop):
    p = project()
    p['recovery'].update(mode='liftoff_timer', timer_s=0., delay_s=0.)
    p['solver']['max_time_s'] = stop
    f = flight(p)
    assert f['samples'][-1]['time_s'] == stop
    assert all(e['time_s'] <= stop for e in f['events'])
    stage = f['stage_history'][0 if stop < 1. else -1]
    assert stage['status'] == 'burning' and stage['burnout_time_s'] is None
    assert f['summary']['deployment_time_s'] is None


def test_motor_delay_exactly_at_horizon_creates_both_children_once():
    p = project()
    p['recovery'].update(mode='motor_delay', delay_s=.2)
    p['motor']['ejection_delay_s'] = 1.
    stop = Stack(p, build_motor(p)).burnout_time + 1. + .2
    p['solver']['max_time_s'] = stop
    f = flight(p)
    assert f['summary']['deployment_time_s'] == stop
    assert [e['event'] for e in f['events'] if e['time_s'] == stop] == ['deployment', 'separation']
    for name in ('upper', 'payload'):
        child = f[name]
        assert child['status'] == 'truncated'
        assert child['release_time_s'] == child['end_time_s'] == stop
        assert len(child['samples']) == 1


@pytest.mark.parametrize('boundary', ['terrain_limit', 'landed'])
def test_discontinuous_cg_change_ends_flight_at_boundary_before_next_ignition(boundary):
    p = project()
    p['solver']['max_time_s'] = 1.6
    p['launch'].update(rail_tilt_deg=4., rail_azimuth_deg=90.)
    p['wind']['speed_m_s'] = 0.
    nominal = flight(p)
    t = nominal['boosters'][0]['release_time_s']
    retained = next(r for r in nominal['samples'] if r['time_s'] == t)
    detached = nominal['boosters'][0]['samples'][0]
    x = retained['east_m']-.05*(retained['east_m']-detached['east_m'])
    east, heights = [-50., x], [0., 0.]
    if boundary == 'landed':
        east.extend([3., 50.])
        heights.extend([10000., 10000.])
    p['terrain'] = dict(east_m=east, north_m=[-50., 50.], elevations_m=[heights, heights])
    p['boosters'][0]['ignition_delay_s'] = 0.
    f = flight(p)
    assert f['status'] == boundary
    assert f['samples'][-1]['time_s'] == t
    assert f['stage_history'][1]['ignition_time_s'] is None
    assert f['events'][-1]['event'] == ('landing' if boundary == 'landed' else boundary)
    if boundary == 'landed':
        assert f['samples'][-1]['altitude_m'] == pytest.approx(f['samples'][-1]['ground_m'])
    else:
        assert f['summary']['landing_speed_m_s'] is None


def test_observation_at_separation_uses_post_impulse_coordinates():
    p = project()
    p['solver']['max_time_s'] = .85
    f = flight(p, observation_times=[.85])
    assert f['observed_heights_m'][0] == pytest.approx(f['samples'][-1]['altitude_m'])


@pytest.mark.parametrize('order', ['standard', 'first_only', 'reverse'])
def test_full_stack_tracks_its_own_low_aft_section(order):
    from tools.v4_qualification import snapshot
    p = load_project(Path(__file__).resolve().parents[1]/'examples'/'三级飞行与脱离级余推.json')
    p['wind']['speed_m_s'] = 0.
    p['solver'].update(max_time_s=600., output_step_s=.12, rtol=1.e-9, atol=1.e-11)
    stages = p['boosters']
    if order == 'reverse':
        stages = stages[::-1]
    elif order == 'first_only':
        stages = stages[:1]
    p['boosters'] = [deepcopy(stages[i % len(stages)]) for i in range(12)]
    f = flight(p)
    assert f['summary']['stage_count'] == 13
    assert len(f['boosters']) == 12
    # Validate every trajectory and impulse ledger, not just the first stage.
    assert len(snapshot(p, f)['sections']) == 15
    tracks = [f, *f['boosters'], f['upper'], f['payload']]
    for track in tracks:
        rows = track['samples']
        assert len(rows) > 1 and track['status'] == 'landed'
        assert rows[-1]['time_s'] > rows[0]['time_s']
        assert rows[-1]['altitude_m'] == pytest.approx(rows[-1]['ground_m'], abs=1.e-6)
    first = f['boosters'][0]
    top = max(first['samples'], key=lambda row: row['altitude_m'])
    assert first['apogee_time_s'] == top['time_s'] > first['release_time_s']
    assert first['apogee_m'] == pytest.approx(top['altitude_m'])
    if order == 'reverse':
        assert first['deployment_time_s'] == pytest.approx(first['apogee_time_s']+.08)
        separation = next(e for e in f['events'] if e['event'] == 'stage_1_separation')
        assert first['apogee_m'] < separation['altitude_m'] + first['launch_cg_height_m']
    else:
        assert next(e['time_s'] for e in f['events'] if e['event']=='rail_exit') < first['release_time_s']
        assert first['release_time_s'] == pytest.approx(.65)
        assert first['samples'][0]['agl_m'] == pytest.approx(1.4105, abs=1.e-4)
        assert first['burnout_time_s'] == first['deployment_time_s'] == pytest.approx(.75)
        assert f['stage_history'][0]['detached_impulse_ns'] == pytest.approx(.65)
        assert 'booster_1_contact_at_release' not in f['assessment']['launch_flags']


@pytest.mark.parametrize('terrain', [True, False])
def test_pad_offset_uses_loaded_cg_and_rail_projection_once(terrain):
    p = project()
    p['launch'].update(rail_tilt_deg=4., rail_azimuth_deg=90.)
    if not terrain:
        del p['terrain']
    f = flight(p)
    height = (p['body']['length_m'] + sum(s['length_m'] for s in p['boosters'])
              - f['samples'][0]['cg_m']) * math.cos(math.radians(4.))
    for i, child in enumerate(f['boosters']):
        stage = p['boosters'][i]
        nose = p['body']['length_m'] + sum(b['length_m'] for b in p['boosters'][i+1:])
        pos = nose + stage.get('dry_cg_m', stage['length_m']/2.)
        retained = next(r for r in f['samples'] if r['time_s'] == child['release_time_s'])
        expected = retained['altitude_m'] + height + (retained['cg_m']-pos)*retained['axis_up']
        assert child['launch_cg_height_m'] == pytest.approx(height, abs=1.e-12)
        assert child['samples'][0]['altitude_m'] == pytest.approx(expected, abs=1.e-8)
    assert f['samples'][0]['altitude_m'] == 0.
    assert f['summary']['apogee_m'] == pytest.approx(max(
        f['summary']['primary_apogee_m'], *(c['apogee_m']-height for c in f['boosters'])))


def test_actual_contact_at_release_still_suppresses_burn_and_recovery(monkeypatch):
    from rocket.section_flight import SectionFlight
    p = load_project(Path(__file__).resolve().parents[1]/'examples'/'三级飞行与脱离级余推.json')
    p['solver']['max_time_s'] = 2.
    solve = SectionFlight.solve

    def on_ground(self):
        if self.loads.index == 0:
            self.state[2] = self.run.terrain.height(*self.state[:2])
        return solve(self)

    monkeypatch.setattr(SectionFlight, 'solve', on_ground)
    f = flight(p)
    first = f['boosters'][0]
    assert first['contact_at_release'] and first['airtime_s'] == 0.
    assert len(first['samples']) == 1 and first['samples'][0]['agl_m'] == 0.
    assert first['release_time_s'] == first['landing_time_s'] == first['apogee_time_s']
    assert first['burnout_time_s'] is first['deployment_time_s'] is None
    assert f['stage_history'][0]['detached_impulse_ns'] == 0.
    assert 'booster_1_contact_at_release' in f['assessment']['launch_flags']


def test_descending_upper_and_payload_start_with_their_own_peak():
    p = project()
    p['recovery'].update(mode='apogee', delay_s=1.)
    f = flight(p)
    for key in ['upper', 'payload']:
        child = f[key]
        assert child['samples'][0]['velocity_m_s'] < 0.
        assert child['apogee_time_s'] == child['release_time_s']
        assert child['apogee_m'] == pytest.approx(child['samples'][0]['altitude_m'])
        assert child['apogee_m'] < f['summary']['primary_apogee_m']
    assert f['summary']['apogee_m'] == f['summary']['primary_apogee_m']
