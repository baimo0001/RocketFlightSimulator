"""Exercise the v4 gate with short local runs and intentionally damaged evidence."""
from collections import Counter
import copy

import numpy as np
import pytest

from tools import v4_qualification as q
from tools.ci import v4_platforms as platforms


def test_fixed_stratification_uses_all_families_and_both_spin_directions():
    ids = q.expected_inputs(q.COUNT)
    assert len(ids) == 1000
    assert len({item['input_sha256'] for item in ids}) == 1000
    assert all(sum(bool(row['reference_sha256']) for row in ids[i:i+10]) == 1 for i in range(0, 1000, 10))
    selected = [item for item in ids if item['reference_sha256']]
    assert Counter(row['family'] for row in selected) == {family: 10 for family in q.FAMILIES}
    for family in q.FAMILIES:
        spins = [q.project(row['index'])['rigid_body']['spin_deg_s'] for row in selected if row['family'] == family]
        assert min(spins) < 0 < max(spins)
    for i in range(10):
        p = q.project(i)
        ref = q.reference(p)
        assert ref['solver']['method'] == 'DOP853' and p['solver']['method'] == 'LSODA'
        assert dict(ref, solver=p['solver']) == p
        assert q.digest(p) == ids[i]['input_sha256']
    assert 'rocket/section_model.py' in q.source_manifest()


def test_independent_mass_integral_and_powered_handoff():
    triangle = dict(curve=[[0., 0.], [1., 2.], [2., 0.]], propellant_mass_kg=1.)
    np.testing.assert_allclose(q.fuel(triangle, np.array([-1., 0., .5, 1., 1.5, 2., 3.])),
                               [1., 1., .875, .5, .125, 0., 0.])
    for i in (8, 9):
        p = q.project(i)
        stages = q.schedule(p)
        key = 'booster_'+str(len(p['boosters']))
        _, drop, burnout = stages[key]
        assert drop < stages['primary'][0] < burnout
        times = np.array([np.nextafter(drop, 0.), drop])
        prior, post = q.expected_mass(p, 'primary', times, 50.)
        released, dry = q.expected_mass(p, key, np.array([drop, burnout]), 50.)
        assert prior - post == pytest.approx(released, abs=1.e-12)
        assert released > dry


@pytest.mark.parametrize('sign', [-1., 1.])
def test_independent_height_check_rejects_double_or_missing_pad_shift(sign):
    p = q.project(9)
    flight = q.run_project(p, compare_models=False)['flight']
    q.snapshot(p, flight)
    first = flight['boosters'][0]['samples'][0]
    first['altitude_m'] += sign*q.pad_height(p)
    with pytest.raises(ValueError, match='booster_1 release height'):
        q.snapshot(p, flight)


def test_numerical_thresholds_are_not_rounded_or_interchanged():
    strict = dict(landing_mm=np.nextafter(1., 0.), event_ms=1., peak_mm=1.)
    assert q.within_limits(strict)
    assert not q.within_limits(dict(strict, landing_mm=1.))
    assert not q.within_limits(dict(strict, event_ms=np.nextafter(1., 2.)))
    assert not q.within_limits(dict(strict, peak_mm=np.nextafter(1., 2.)))
    assert not q.within_limits(dict(strict, peak_mm=float('nan')))


def test_sample_checks_reject_unit_but_incorrect_attitudes_and_hidden_errors():
    p = q.project(1)
    flight = q.run_project(p, compare_models=False)['flight']
    q.snapshot(p, flight)
    for key, value, reason in [
        ('axis_up', -.25, 'axis_error'), ('torque_x_nm', 10., 'torque_error_nm'),
        ('alpha_y_rad_s2', -1.e5, 'torque_error_nm'), ('ground_m', 1., 'ground_error_m'),
        ('velocity_east_m_s', 1.e6, 'velocity_error_m_s'), ('inertia_y_kg_m2', 0., 'inertia'),
        ('omega_z_rad_s', float('nan'), 'non-finite'), ('mass_kg', .1, 'mass increased'),
    ]:
        row = flight['samples'][12]
        old, row[key] = row[key], value
        with pytest.raises(ValueError, match=reason):
            q.snapshot(p, flight)
        row[key] = old
    flight['samples'][12].update(qw=0., qx=1., qy=0., qz=0.)
    with pytest.raises(ValueError, match='axis_error'):
        q.snapshot(p, flight)


def test_stream_integrity_and_local_runs_cannot_qualify(tmp_path):
    path = tmp_path / 'sample.jsonl'
    assert q.capture(path, 1, 1) == 0
    meta, rows, _ = platforms.read(path)
    assert meta['batch']['ci'] is False
    assert len(rows) == 1 and not rows[0]['errors']
    assert rows[0]['reference']['solver'] == 'DOP853'
    with pytest.raises(ValueError, match='CI identity'):
        platforms.validate_header(meta, 'macOS-arm64', meta['batch'], meta['files'], q.expected_inputs(1))
    with pytest.raises(FileExistsError):
        q.capture(path, 1, 1)
    raw = path.read_bytes()
    for modified in (raw[:-1], raw.replace(b'"landed"', b'"failed"', 1), raw + raw.splitlines(keepends=True)[1]):
        path.write_bytes(modified)
        with pytest.raises(ValueError, match='incomplete or was modified'):
            platforms.read(path)


def _fixture():
    # This in-memory test fixture reuses one local trajectory. No CI artifact is produced.
    inputs = q.expected_inputs(1)
    row = q.run(0)
    assert not row['errors']
    batch = dict(ci=True, commit='fixture', repository='test/demo', run='7', attempt=2, workflow='test')
    manifest = {'test': 'hash'}
    records = {}
    for name, (system, arch, runner_os, runner_arch) in q.PLATFORMS.items():
        env = dict(q.environment(), system=system, arch=arch, runner_os=runner_os, runner_arch=runner_arch)
        header = dict(batch=batch, files=manifest, source=q.digest(manifest), inputs_sha256=q.digest(inputs),
                      environment=env, platform=name, version=q.__version__, protocol=q.PROTOCOL,
                      count=1, comparisons=1, rows_sha256='memory', workers=1)
        records[name] = copy.deepcopy((header, [row], 'memory'))
    return records, inputs, batch, manifest


def test_pair_gate_checks_native_identity_references_and_independent_platforms():
    records, inputs, batch, manifest = _fixture()

    def compare():
        return platforms.compare(records, inputs, batch, manifest)

    report = compare()
    assert report['passed'] and len(report['comparisons']) == 9
    meta, rows, _ = records['Windows-x64']
    for key in ('attempt', 'commit', 'run', 'workflow', 'repository'):
        meta['batch'][key] = 'changed'
        with pytest.raises(ValueError, match='identity'):
            compare()
        meta['batch'][key] = batch[key]
    for key, value in [('source', 'other'), ('platform', 'macOS-arm64'), ('inputs_sha256', 'changed')]:
        old, meta[key] = meta[key], value
        with pytest.raises(ValueError):
            compare()
        meta[key] = old
    meta['environment']['arch'] = 'arm64'
    with pytest.raises(ValueError, match='native platform'):
        compare()
    meta['environment']['arch'] = 'AMD64'
    ref = rows[0].pop('reference')
    with pytest.raises(ValueError, match='reference'):
        compare()
    rows[0]['reference'] = ref
    rows[0]['input_sha256'] = 'other'
    with pytest.raises(ValueError, match='changed input'):
        compare()
    rows[0]['input_sha256'] = inputs[0]['input_sha256']
    # Both local solvers move by an equal amount, so only the cross-platform
    # comparisons detect the problem.
    for capture in (rows[0], ref):
        capture['sections']['primary']['xy'][0] += .002
    report = compare()
    assert not report['passed']
    assert report['comparisons']['macOS-arm64/Windows-x64/LSODA']['failures'] == [0]
    assert report['comparisons']['macOS-x86_64/Windows-x64/DOP853']['failures'] == [0]
    assert not report['comparisons']['Windows-x64/LSODA-DOP853']['failures']


def test_actions_revision_and_attempt_must_be_real(monkeypatch):
    commit = '1'*40
    monkeypatch.setattr(q, '_git', lambda *args: commit if args[0] == 'rev-parse' else '')
    for key, value in dict(ACTIONS='true', SHA=commit, REPOSITORY='test/demo', WORKFLOW_REF='test/ref',
                           RUN_ID='123', RUN_ATTEMPT='3').items():
        monkeypatch.setenv('GITHUB_'+key, value)
    assert q.batch_identity(True)['attempt'] == 3
    monkeypatch.setenv('GITHUB_SHA', '2'*40)
    with pytest.raises(ValueError, match='checkout'):
        q.batch_identity(True)
    monkeypatch.setenv('GITHUB_SHA', commit)
    monkeypatch.delenv('GITHUB_RUN_ATTEMPT')
    with pytest.raises(ValueError, match='attempt'):
        q.batch_identity(True)


def test_release_gate_rejects_python_fallback_on_any_track():
    row = dict(sections=dict(primary=dict(calc_path='compiled')))
    row['reference'] = copy.deepcopy(row)
    q.require_compiled(row)
    row['reference']['sections']['booster_1'] = dict(calc_path='python')
    with pytest.raises(ValueError, match='booster_1'):
        q.require_compiled(row)
