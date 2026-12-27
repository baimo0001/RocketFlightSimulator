"""Section statistics count distinct flying parts, and union risk counts trials."""
import csv
import json
from pathlib import Path
from xml.etree import ElementTree

import pytest

from rocket.dispersion import run_dispersion
from rocket.dispersion_report import export_dispersion
from rocket.dispersion_stats import display_summary, section_statistics, summarize_trials
from rocket.project import load_project


ZONE = dict(name='圆心', east_m=0., north_m=0., radius_m=1.)


def _row(index, east, north, **fields):
    return dict(index=index, status='landed', valid=True, error=None,
                east_m=east, north_m=north, inputs={}, deployment_altitude_m=None, **fields)


def test_joint_is_by_trial_including_incomplete_and_unreleased():
    rows = [
        _row(1, 0., 0., upper_status='landed', upper_east_m=1., upper_north_m=0.,
             booster_1_status='landed', booster_1_east_m=.5, booster_1_north_m=0.),
        _row(2, 3., 4., upper_status='not_released', booster_1_status='terrain_limit'),
        _row(3, 0., 8., upper_status='not_released', booster_1_status='landed',
             booster_1_east_m=-40., booster_1_north_m=6.),
        dict(_row(4, None, None, upper_status='truncated', booster_1_status='landed',
                  booster_1_east_m=-.5, booster_1_north_m=0.), status='terrain_limit', valid=False),
        dict(_row(5, None, None), status='failed', valid=False, error='no solution'),
    ]
    result = summarize_trials(rows, dict(trials=7, risk_zones=[ZONE]))
    sections = result['section_landings']
    parts, joint = sections['parts'], sections['joint']
    assert parts['primary']['count'] == result['all_landings']['count'] == 3
    assert parts['upper']['not_released'] == parts['upper']['unknown'] == 2
    assert parts['booster_1']['ellipse']['rank'] == 2
    assert parts['booster_1']['risks'][0]['hits'] == 2
    assert joint['count'] == 7
    assert joint['complete_trials'] == 2
    assert joint['incomplete_trials'] == 3
    assert joint['max_distance_m'] == pytest.approx((40**2 + 6**2)**.5)
    assert joint['bounds'] == dict(east_min_m=-40., east_max_m=3., north_min_m=0., north_max_m=8.)
    zone = joint['risks'][0]
    assert (zone['hits'], zone['misses'], zone['unknown']) == (2, 1, 2)
    assert zone['fraction'] == pytest.approx(2/3)
    assert (zone['min_fraction'], zone['max_fraction']) == (.4, .8)
    json.dumps(result, allow_nan=False)


def test_parts_inferred_for_empty_trials_and_missing_data():
    p = dict(boosters=[{}, {}], separation=dict(enabled=True, layout='split', payload_mass_kg=.1))
    for rows in ([], [dict(status='failed', error='solver')],
                 [dict(status='landed', east_m=float('nan'), north_m=0., payload_status='landed')]):
        sections = section_statistics(rows, dict(risk_zones=[ZONE]), p)
        assert list(sections['parts']) == ['primary', 'upper', 'payload', 'booster_1', 'booster_2']
        assert all(part['unknown'] == len(rows) for part in sections['parts'].values())
        assert sections['joint']['bounds'] is None
        zone = sections['joint']['risks'][0]
        assert zone['unknown'] == len(rows)
        assert zone['fraction'] is None
    assert section_statistics([_row(1, 0., 0.)], dict(risk_zones=[])) is None


def test_multistage_export_and_snapshot_roundtrip(tmp_path):
    from rocket.dispersion_ui import _summary

    p = load_project(Path(__file__).resolve().parents[1] / 'examples' / '山谷两级与六自由度.json')
    result = run_dispersion(p, dict(trials=3, workers=1, auto_stop=False, numerical_preset='project',
                                    latitude_deg=30., longitude_deg=179.9999,
                                    risk_zones=[dict(ZONE, radius_m=1.e4, name='=test')]))
    sections = result['summary']['section_landings']
    assert sections['parts']['booster_1']['count'] == 3
    assert sections['joint']['risks'][0]['hits'] == 3
    assert sections['joint']['count'] >= 6
    text = _summary(result)
    assert '第 1 级' in text and '联合命中' in text and '主段诊断' in text
    report = export_dispersion(result, tmp_path).read_text(encoding='utf-8')
    assert 'sections.csv' in report and '各段落点与联合范围' in report
    with (tmp_path/'trials.csv').open(encoding='utf-8-sig') as stream:
        trials = list(csv.DictReader(stream))
    assert all(r['booster_1_status'] == 'landed' and r['stage_count'] == '2' for r in trials)
    assert float(trials[0]['booster_1_east_m']) == result['trials'][0]['booster_1_east_m']
    with (tmp_path/'sections.csv').open(encoding='utf-8-sig') as stream:
        csv_stats = {r['section']: r for r in csv.DictReader(stream)}
    assert csv_stats['joint']['zone_hits'] == '3'
    assert csv_stats['joint']['zone_name'] == "'=test"
    assert csv_stats['booster_1']['count'] == '3'
    geo = json.loads((tmp_path/'landing.geojson').read_text(encoding='utf-8'))
    kinds = [f['properties']['kind'] for f in geo['features']]
    assert kinds.count('booster_1') == 3 and 'booster_1_ellipse' in kinds and 'joint_bounds' in kinds
    assert '第 1 级' in (tmp_path/'map.html').read_text(encoding='utf-8')
    ElementTree.parse(tmp_path/'landing.kml')
    snapshot = json.loads((tmp_path/'result.json').read_text(encoding='utf-8'))
    snapshot['summary'].pop('section_landings')
    assert display_summary(snapshot)['section_landings'] == sections
    assert 'section_landings' not in snapshot['summary']
