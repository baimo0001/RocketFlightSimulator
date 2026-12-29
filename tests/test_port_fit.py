"""First-flight reconstruction guards, external timing pairs and result integrity."""
import csv
from copy import deepcopy
import json
from pathlib import Path

import numpy as np
import pytest

from rocket.kernel import integrate_flight
from rocket.motor import build_motor, trapezoid
from rocket.port_fit import apply_port_fit, calibrate_port, export_port_fit
from rocket.port_log import read_port_log
from rocket.project import ProjectError, load_project


@pytest.fixture(scope='module')
def dataset(tmp_path_factory):
    p = load_project(Path(__file__).resolve().parents[1]/'examples'/'时间补偿与静压误差.json')
    p['recovery'].update(mode='apogee', filter_delay_s=.09, static_pressure_cp=0.)
    actual = deepcopy(p)
    actual['recovery']['static_pressure_cp'] = .046
    actual['motor']['curve'] = [[t, f*1.0168] for t, f in actual['motor']['curve']]
    f = integrate_flight(actual, build_motor(actual), dict(skip_risk=True, record_sensor=True),
                         retain_samples=False, ascent_only=True)
    # Two samples at 50 Hz, with the pressure channel held initially. The
    # external timing pair should override, not add to, the project's 90 ms.
    frames = f['sensor_samples']
    path = tmp_path_factory.mktemp('first-flight')/'记录.csv'
    with path.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['time_s', 'pressure_pa', 'axial_specific_force_m_s2'])
        for i, row in enumerate(frames):
            pressure = frames[max(0, i-2)]['port_pressure_pa']
            writer.writerow([row['time_s'], pressure-123., row['axial_specific_force_m_s2']+.17])
    events = dict(ignition=0., liftoff=frames[0]['time_s'], pressure_reference=.30, pressure_output=.34)
    return p, read_port_log(path, events=events)


@pytest.fixture(scope='module')
def fitted(dataset):
    return calibrate_port(*dataset)


def test_measured_pressure_pair_replaces_existing_lag(dataset, fitted):
    p, log = dataset
    assert fitted['pressure_lag_s'] == pytest.approx(.04)
    assert fitted['pressure_lag_se_s'] is None
    assert fitted['static_pressure_cp'] == pytest.approx(.046, abs=.003)
    assert fitted['pressure_offset_pa'] == pytest.approx(-123., abs=1.)
    assert fitted['acceleration_bias_m_s2'] == pytest.approx(.17, abs=.015)
    assert fitted['record']['source_sha256'] == log['source_sha256']
    updated = apply_port_fit(p, fitted, include_trigger=False)
    assert updated['recovery']['filter_delay_s'] == pytest.approx(.04)
    assert updated['recovery']['mode'] == 'apogee'
    assert p['recovery']['filter_delay_s'] == .09
    assert fitted['trigger'] and not fitted['trigger_error']
    assert updated['motor']['curve'] != p['motor']['curve']


@pytest.mark.parametrize('count', [1, 6])
def test_cancellation_does_not_change_inputs(dataset, count):
    p, log = dataset
    original = deepcopy(dataset)
    calls = 0

    def cancel():
        nonlocal calls
        calls += 1
        return calls >= count

    with pytest.raises(ProjectError, match='取消'):
        calibrate_port(p, log, cancel=cancel)
    assert calls >= count and dataset == original


@pytest.mark.parametrize('name', ['pressure_pa', 'acceleration_m_s2'])
def test_constant_channel_cannot_identify_calibration(dataset, name):
    p, log = dataset
    flat = dict(log, **{name: [log[name][0]]*len(log[name])})
    with pytest.raises(ProjectError):
        calibrate_port(p, flat)


@pytest.mark.parametrize('problem', ['short', 'no_coast', 'missing_block', 'timestamp_backwards'])
def test_truncated_clock_and_dropout_are_rejected(dataset, problem):
    p, raw = dataset
    log = deepcopy(raw)
    for key in ('time_s', 'pressure_pa', 'acceleration_m_s2'):
        if problem == 'short':
            log[key] = log[key][:17]
        elif problem == 'no_coast':
            log[key] = log[key][:105]
        elif problem == 'missing_block':
            del log[key][125:175]
    if problem == 'timestamp_backwards':
        log['time_s'][30] = log['time_s'][28]
    with pytest.raises(ProjectError):
        calibrate_port(p, log)


@pytest.mark.parametrize('key', ['liftoff', 'apogee'])
def test_external_events_require_same_clock_as_record(dataset, key):
    p, raw = dataset
    events = {**raw['events'], key: .32 if key == 'liftoff' else 6.}
    with pytest.raises(ProjectError):
        calibrate_port(p, dict(raw, events=events))


@pytest.mark.parametrize('group, key, value', [('separation', 'layout', 'top'), ('separation', 'target_m', 55.),
                                                ('motor', 'dry_mass_kg', .042), ('recovery', 'delay_s', .312)])
def test_changed_project_cannot_receive_stale_fit(dataset, fitted, group, key, value):
    changed = deepcopy(dataset[0])
    changed[group][key] = value
    with pytest.raises(ProjectError):
        apply_port_fit(changed, fitted, include_trigger=False)


def test_application_returns_fresh_copy_and_prevents_double_scaling(dataset, fitted):
    first = apply_port_fit(dataset[0], fitted)
    with pytest.raises(ProjectError):
        apply_port_fit(first, fitted)
    second = apply_port_fit(dataset[0], fitted)
    assert second == first
    first['motor']['curve'][1][1] = 0.
    assert second['motor']['curve'] == fitted['fitted_project']['motor']['curve']


def test_export_cannot_overwrite_existing_data(dataset, fitted, tmp_path):
    folder = tmp_path/'existing'
    folder.mkdir()
    saved = folder/'ascent.json'
    saved.write_text('do not replace', encoding='utf-8')
    with pytest.raises(ProjectError):
        export_port_fit(fitted, folder)
    assert list(folder.iterdir()) == [saved]
    assert saved.read_text(encoding='utf-8') == 'do not replace'
    folder = tmp_path/'new'
    export_port_fit(fitted, folder)
    detail = json.loads((folder/'fit.json').read_text(encoding='utf-8'))
    assert detail['record']['source_name'] == '记录.csv'
    assert detail['original_count'] == len(dataset[1]['time_s'])
    assert load_project(folder/'fitted.json')['recovery']['mode'] == 'apogee'
    assert load_project(folder/'ascent.json')['recovery']['mode'] == 'ascent_altitude'
    with (folder/'residuals.csv').open(encoding='utf-8-sig') as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == len(fitted['samples'])
    residuals = [float(r['pressure_pa'])-float(r['fitted_pressure_pa']) for r in rows]
    assert np.sqrt(np.mean(np.square(residuals))) == pytest.approx(fitted['pressure_rmse_pa'])
    with (folder/'thrust.csv').open(encoding='utf-8-sig') as stream:
        points = list(csv.DictReader(stream))
    impulse = trapezoid([float(r['thrust_n']) for r in points], [float(r['time_s']) for r in points])
    assert impulse == pytest.approx(fitted['total_impulse_ns'])
