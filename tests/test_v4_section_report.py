"""Event identity and display tests use synthetic frames, independent of integration."""
import csv
from pathlib import Path

from rocket.pipeline import run_project
from rocket.project import load_project
from rocket.replay import replay_data
from rocket.report import event_label, export_report, report_events, section_event_rows


def _sample(t, spin, thrust):
    return dict(time_s=t, east_m=0., north_m=1., altitude_m=12., velocity_m_s=3.,
                qw=0., qx=1., qy=0., qz=0., omega_x_rad_s=1., omega_y_rad_s=-2.,
                omega_z_rad_s=spin, thrust_n=thrust, remaining_propellant_kg=.01,
                recovery_cda_m2=.2)


def _section(t, spin, thrust, event, status):
    first = _sample(t, spin, thrust)
    final = _sample(3., spin, 0.)
    return dict(samples=[first, final], events=[dict(final, event=event)],
                release_time_s=t, status=status)


def test_same_time_events_have_independent_sources_and_attitudes():
    primary = _section(0., 1., 14., 'burnout', 'truncated')
    booster = _section(1., -2., 3., 'burnout', 'truncated')
    upper = _section(1., 3., 0., 'deployment', 'landed')
    payload = _section(1., 4., 0., 'terrain_limit', 'terrain_limit')
    primary.update(boosters=[booster, dict(status='not_released', samples=[])],
                   upper=upper, payload=payload)
    data = replay_data(dict(project={}, flight=primary))
    assert data['eventSections'] == ['primary', 'booster_1', 'upper', 'payload']
    assert [e[2] for e in data['events']] == ['burnout', 'stage_1_burnout', 'upper_deployment',
                                             'payload_terrain_limit']
    assert [t['motion'][0][2] for t in data['tracks']] == [1., -2., 3., 4.]
    assert [t['frames'][0][7] for t in data['tracks']] == [14., 3., 0., 0.]
    assert data['inactive'] == [dict(id='booster_2', label='第 2 级分离体', status='未分离')]
    assert payload['events'][0]['event'] == 'terrain_limit'
    assert '滑翔机' in data['events'][-1][1]
    assert '地形边界' in data['events'][-1][1]


def test_authoritative_empty_events_do_not_infer_landing_or_shared_peak():
    flight = _section(0., 1., 0., 'apogee', 'landed')
    child = _section(1., 0., 0., 'deployment', 'truncated')
    child.update(events=[], apogee_time_s=1., landing_time_s=3.)
    flight['upper'] = child
    assert report_events(flight) == flight['events']
    child.pop('events')
    child.update(apogee_time_s=.5, landing_time_s=None)
    assert report_events(flight) == flight['events']
    child.update(status='landed', landing_time_s=3.)
    owner, event = section_event_rows(flight)[-1]
    assert (owner, event_label(flight, event)) == ('upper', '上段落地')


def _rows(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


def test_export_stage_tables_with_optional_columns(tmp_path):
    project = load_project(Path(__file__).parents[1] / 'examples' / '山谷两级与六自由度.json')
    result = run_project(project, compare_models=False)
    flight = result['flight']
    flight['stage_history'] = [
        dict(stage=1, ignition_time_s=0., status='separated'),
        dict(stage=2, ignition_time_s=.97, delivered_impulse_ns=2.1, status='burned_out')]
    flight['separation_checks'] = [dict(time_s=.85, section='booster_1', mass_error_kg=0.,
                                        cg_error_m=1e-13, angular_error_kg_m2_s=4.e-12)]
    document = export_report(result, tmp_path).read_text(encoding='utf-8')
    for name in ('stage_history.csv', 'separation_checks.csv', 'booster_1.csv', 'attitude.png',
                 'stage_thrust.png', 'separation.png'):
        assert name in document and (tmp_path / name).stat().st_size > 0
    assert '分离守恒审核' in document and '各级动力时序' in document
    assert _rows(tmp_path/'stage_history.csv')[1]['delivered_impulse_ns'] == '2.1'
    assert _rows(tmp_path/'separation_checks.csv')[0]['angular_error_kg_m2_s'] == '4e-12'
    assert len(_rows(tmp_path/'booster_1.csv')) == len(flight['boosters'][0]['samples'])
    assert {r['section'] for r in _rows(tmp_path/'events.csv')} == {'primary', 'booster_1'}
