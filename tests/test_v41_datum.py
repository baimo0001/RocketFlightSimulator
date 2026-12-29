"""Checks which distinguish a common ignition datum from two consistent solvers."""
import math
from pathlib import Path

import numpy as np
import pytest

from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.pipeline import run_project
from rocket.project import default_project, load_project
from rocket.recovery_metrics import altimeter_samples
from rocket.replay import replay_data
from rocket.report import summary_text
from rocket.terrain import Terrain


@pytest.mark.parametrize('terrain', [False, True])
def test_all_sections_have_one_height_and_one_contact_surface(terrain):
    p = load_project(Path('examples/三级飞行与脱离级余推.json'))
    if not terrain:
        del p['terrain']
    result = run_project(p, compare_models=False)
    f = result['flight']
    info = f['summary']
    h0 = info['launch_cg_height_m']
    assert h0 == pytest.approx(.55397759, abs=1.e-7)
    assert f['events'][0]['agl_m'] == pytest.approx(h0)
    assert f['samples'][0]['altitude_m'] == 0.
    sections = dict(primary=f, booster_1=f['boosters'][0], booster_2=f['boosters'][1],
                    upper=f['upper'], payload=f['payload'])
    ground = Terrain(p['terrain']) if terrain else None
    for name, part in sections.items():
        rec = info if name == 'primary' else part
        assert part['status'] == 'landed'
        if name != 'primary':
            assert rec['apogee_m'] == info[name+'_apogee_m']
        for point in [part['events'][-1], part['samples'][-1]]:
            assert point['altitude_m'] == point['ground_m']
            assert point['agl_m'] == 0.
            z = ground.height(point['east_m'], point['north_m']) if ground else 0.
            assert point['ground_m'] + h0 == pytest.approx(z, abs=1.e-10)
            if terrain:
                assert rec['landing_ground_m'] == pytest.approx(z, abs=1.e-10)
    first = sections['booster_1']['samples'][0]
    retained = next(s for s in f['samples'] if s['time_s'] == first['time_s'])
    stage, second = p['boosters']
    half = stage['length_m'] / 2.
    dry = stage['dry_mass_kg']
    fuel = first['mass_kg'] - dry
    cg = (stage.get('dry_cg_m', half)*dry + stage.get('propellant_cg_m', half)*fuel) / first['mass_kg']
    position = p['body']['length_m'] + second['length_m'] + cg
    relative = (retained['cg_m'] - position) * retained['axis_up']
    assert relative < 0.
    assert first['altitude_m'] - retained['altitude_m'] == pytest.approx(relative, abs=1.e-10)
    assert '所有轨迹和峰高以点火整箭重心为零' in summary_text(result)
    # Force selection of a different highest section to catch a second subtraction.
    alt = dict(f, summary=dict(info, primary_apogee_m=0.))
    assert altimeter_samples(alt)[-1]['altitude_m'] == f['upper']['samples'][-1]['altitude_m']
    if not terrain:
        assert np.all(np.array(replay_data(result)['grid']['z']) == -h0)


def test_free_flight_zero_and_negative_dense_observations():
    p = default_project()
    p['rigid_body'] = {}
    motor = build_motor(p)
    provided = integrate_flight(p, motor, initial_state=[0.,0.,120.,0.,0.,10.])
    assert provided['summary']['launch_cg_height_m'] == 0.
    assert provided['samples'][-1]['ground_m'] == 0.
    f = integrate_flight(p, motor)
    stop = f['summary']['flight_time_s']
    h0 = f['summary']['launch_cg_height_m']
    heights = integrate_flight(p, motor, observation_times=[stop-.01, stop, stop+1.])['observed_heights_m']
    assert -h0 < heights[0] < 0.
    assert heights[1:] == [-h0, -h0]


def test_backslide_stops_at_tail_support_before_rail_exit():
    p = default_project()
    p['rigid_body'] = {}
    p['motor'].update(curve=[[0.,0.],[.015,6.],[.04,6.],[.05,0.]], propellant_mass_kg=.001)
    p['solver']['max_time_s'] = 1.
    f = integrate_flight(p, build_motor(p))
    assert f['status'] == 'no_rail_exit'
    assert 0. < f['summary']['flight_time_s'] < .3
    assert abs(f['samples'][-1]['altitude_m']) < 1.e-10
    assert math.isclose(f['samples'][-1]['agl_m'], f['summary']['launch_cg_height_m'])
