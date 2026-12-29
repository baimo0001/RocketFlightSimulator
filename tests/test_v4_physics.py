"""Independent invariants and event boundaries for the optional 4.0 models."""
import copy
import json
import math
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from scipy.integrate import solve_ivp

from rocket.motor import build_motor
from rocket.pipeline import run_project
from rocket.project import ProjectError, default_project, load_project, save_project, validate_project
from rocket.rigid import basis, euler_rates, initial, qdot
from rocket.scenarios import compare, export_comparison, snapshot
from rocket.stages import Stack, StackedMass
from rocket.terrain import Terrain, read_dem

EXAMPLES = Path(__file__).resolve().parents[1]/'examples'


def valley():
    return load_project(EXAMPLES/'山谷两级与六自由度.json')


def test_free_rigid_body_conserves_energy_and_angular_momentum():
    inertia = np.asarray([.5, .7, .9])
    start = np.asarray([1., 0., 0., 0., 1., 2., 3.])
    def rhs(t, y):
        return qdot(y[:4], y[4:])+euler_rates(y[4:], (0.,)*3, inertia)
    sol = solve_ivp(rhs, (0., 12.), start, method='DOP853', rtol=1.e-11, atol=1.e-13)
    assert sol.success
    for y in sol.y.T:
        np.testing.assert_allclose(np.asarray(basis(y[:4])).T@(inertia*y[4:]), inertia*start[4:],
                                   rtol=0., atol=2.e-10)
        assert np.linalg.norm(y[:4]) == pytest.approx(1., abs=2.e-10)
        assert np.dot(inertia, y[4:]**2) == pytest.approx(np.dot(inertia, start[4:]**2), abs=2.e-10)


def test_roll_analytic_axis_and_pitch():
    axis = (.6, 0., .8)
    q = initial(axis, 32.)
    sol = solve_ivp(lambda t, y: qdot(y, (0.,0.,math.pi)), (0, .5), q, rtol=1.e-11, atol=1.e-13)
    np.testing.assert_allclose(sol.y[:,-1], initial(axis, 122.), atol=1.e-10)
    np.testing.assert_allclose(basis(sol.y[:,-1])[2], axis, atol=1.e-10)
    assert euler_rates((0.,0.,0.), (2.,6.,-4.), (1.,2.,.5)) == (2.,3.,-8.)


def test_flat_zero_roll_reduces_to_basic_model():
    p = default_project()
    a = run_project(p, compare_models=False)['flight']
    p.update(rigid_body={}, terrain=dict(east_m=[-2., 2.], north_m=[-2., 2.],
                                        elevations_m=[[8., 8.], [8., 8.]]))
    b = run_project(p, compare_models=False)['flight']
    assert a['status'] == b['status'] == 'landed'
    assert a['summary']['apogee_m'] == pytest.approx(b['summary']['apogee_m'], abs=1.e-5)
    assert all(row['roll_rate_deg_s']==0. for row in b['samples'])


def test_raster_order_and_csv_origins(tmp_path):
    asc = tmp_path/'surface.asc'
    header = 'ncols 2\nnrows 2\nxllcorner 8\nyllcorner 18\ncellsize 2\nNODATA_value -9999\n'
    asc.write_text(header+'6 8\n2 4\n')
    csv = tmp_path/'surface.csv'
    csv.write_text('east_m,north_m,elevation_m\n9,19,2\n11,19,4\n9,21,6\n11,21,8\n')
    a = read_dem(asc, 10., 20.)
    assert a == read_dem(csv, 10., 20.)
    surface = Terrain(a)
    assert surface.origin == 5.
    assert surface.height(.5, -.25) == 0.
    assert surface.height(-1, 1) == 1.
    asc.write_text(header+'6 -9999\n2 4\n')
    with pytest.raises(ProjectError, match='NODATA'):
        read_dem(asc, 10., 20.)
    csv.write_text('east_m,north_m,elevation_m\n9,19,2\n9,19,2\n')
    with pytest.raises(ProjectError, match='重复'):
        read_dem(csv)


@pytest.mark.parametrize('offset', [0., 1.25])
def test_thin_ridge_first_hit_preempts_later_event(offset):
    profile = [0., 0., 10., 0., 0.]
    ground = Terrain(dict(east_m=[-1., 4., 4.01, 4.02, 11.], north_m=[-1., 1.],
                          elevations_m=[profile, profile]))
    def point(t):
        return np.asarray([10.*t, 0., 5.])
    sol = SimpleNamespace(t=np.asarray([0., 1.]), y=np.column_stack((point(0),point(1))),
                          sol=point, t_events=[np.array([]), np.array([1.])],
                          y_events=[np.array([]), np.asarray([point(1)])])
    ground.first_contact(sol, 0, offset)
    assert sol.t[-1] == pytest.approx(.4005 + .0001*offset, abs=1.e-11)
    assert sol.t_events[0][0] == sol.t[-1]
    assert not sol.t_events[1].size and not sol.y_events[1].size


def test_valley_can_descend_below_pad_and_grid_exit_has_no_landing():
    p = valley()
    p['terrain'] = dict(east_m=[-900.,900.], north_m=[-900.,900.], elevations_m=[[120.,-120.]]*2)
    f = run_project(p)['flight']
    assert f['status']=='landed'
    last = f['samples'][-1]
    assert last['altitude_m'] < -1.
    assert last['ground_m'] == pytest.approx(last['altitude_m'], abs=1.e-7)
    p['terrain'] = dict(east_m=[-1.,1.], north_m=[-1.,1.], elevations_m=[[0.,0.]]*2)
    f = run_project(p)['flight']
    assert f['status']=='terrain_limit'
    assert f['east_m'] is None and f['north_m'] is None
    assert f['events'][-1]['event']=='terrain_limit'
    assert f['summary']['landing_ground_m'] is None


def test_three_stages_have_two_mass_jumps_and_five_distinct_tracks():
    p = load_project(EXAMPLES/'山谷三级与分段回收.json')
    stack = Stack(p, build_motor(p))
    masses = StackedMass(p, stack, {})
    for i, time in enumerate(stack.releases):
        before = masses.at(time-1.e-8)
        after = masses.at(time)
        assert before.mass_kg-after.mass_kg == pytest.approx(p['boosters'][i]['dry_mass_kg'], abs=1.e-9)
        assert before.inertia_kg_m2 > after.inertia_kg_m2 > 0.
        assert stack.at(time+.01)[0] == 0.
    f = run_project(p)['flight']
    names = [e['event'] for e in f['events']]
    assert names[3:9] == ['stage_1_burnout','stage_1_separation','stage_2_ignition',
                          'stage_2_burnout','stage_2_separation','stage_3_ignition']
    for part in (f, *f['boosters'], f['upper'], f['payload']):
        assert part['status']=='landed'
        last = part['samples'][-1]
        assert last['ground_m'] == pytest.approx(last['altitude_m'], abs=1.e-6)
    assert {v['stage'] for v in f['samples']} == {1,2,3}
    assert f['summary']['apogee_m'] == max(f['summary']['primary_apogee_m'],f['upper']['apogee_m'],
                                            *(b['apogee_m'] for b in f['boosters']))


def test_incomplete_and_no_lift_never_ignite_upper():
    p = valley()
    p['solver']['max_time_s'] = .35
    for status in ('truncated', 'no_liftoff'):
        f = run_project(p)['flight']
        assert f['status']==status
        assert all('stage_2' not in e['event'] for e in f['events'])
        assert f['boosters'][0]['status']=='not_released'
        assert f['summary']['stage_separations']==0
        p['solver']['max_time_s'] = 100.
        p['boosters'][0]['curve'] = [[0.,0.],[.1,.05],[1.,0.]]


def test_schema_round_trip_and_invalid_models(tmp_path):
    p = valley()
    out = tmp_path/'demo.json'
    save_project(p, out)
    assert json.loads(out.read_text())['schema_version']==4
    assert load_project(out)==p
    for bad in (dict(rigid_body={'roll_damping':-1}), dict(terrain={}), dict(boosters=[]),
                dict(attitude=dict(p['attitude'], mode='A')), dict(variants=[dict(name='X',project={'variants':[]})])):
        with pytest.raises(ProjectError):
            validate_project({**p, **bad})


def test_paired_design_is_reproducible_and_inputs_remain_immutable(tmp_path):
    p = default_project()
    p['variants'] = [dict(name='完全相同',project=snapshot(p))]
    original = copy.deepcopy(p)
    result = compare(p, dict(trials=3, workers=1, seed=7))
    assert result['summary'][0]['paired']==3
    assert result['summary'][0]['p95_landing_distance_m']==0.
    assert result['summary'][0]['mean_delta_height_m']==0.
    assert p==original
    export_comparison(result,tmp_path)
    assert len((tmp_path/'paired.csv').read_text().splitlines())==4
    assert json.loads((tmp_path/'paired.json').read_text())['config']['auto_stop'] is False
