"""Check error gating, physical units, static calibration and paired stochastic streams."""
from pathlib import Path
import csv
import json

import pytest

from rocket.accelerometer import Accelerometer
from rocket.accel_calibration import axis_settings, correct_axial, read_six_faces
from rocket.atmosphere import G0
from rocket.calibration import project_signature
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.port_log import read_port_log
from rocket.project import ProjectError, default_project, load_project, save_project, validate_project
from rocket.recovery_metrics import sampling_description

ROOT = Path(__file__).resolve().parents[1]


def project(**opts):
    p = load_project(ROOT/'examples/惯性辅助与静压修正.json')
    p['recovery'].update(opts)
    return p


def simulate(p, seed=None):
    return integrate_flight(p, build_motor(p), dict(skip_risk=True, record_sensor=True, sensor_seed=seed),
                            retain_samples=False)


def test_default_and_pre_switch_migration_round_trip(tmp_path):
    assert default_project()['recovery']['accel_errors_enabled'] is False
    p = project(accel_scale_error_pct=3., accel_offset_error_mg=80.)
    p['recovery'].pop('accel_errors_enabled')
    path = tmp_path/'old.json'
    path.write_text(json.dumps(p), encoding='utf-8')
    old = load_project(path)
    assert old['recovery']['accel_errors_enabled'] is True
    old['recovery']['accel_errors_enabled'] = False
    save_project(old, path)
    assert load_project(path)['recovery'] == old['recovery']


def test_off_bypasses_all_accel_terms_without_changing_pressure_and_time():
    params = dict(accel_errors_enabled=False, accel_scale_bias_pct=2., accel_scale_error_pct=3.,
                  accel_offset_mg=50., accel_offset_error_mg=80., accel_pad_samples=25,
                  accel_cal_scale_pct=-2., accel_cal_offset_mg=-20., accel_noise_m_s2=50., accel_bias_std_m_s2=5.)
    common = dict(inertial_skew_s=.025, inertial_skew_std_s=.01, deploy_altitude_m=180.)
    off = project(**params, **common)
    ideal = project(accel_noise_m_s2=0., accel_bias_std_m_s2=0., **common)
    a, b = simulate(off, 100), simulate(ideal, 100)
    assert a['summary']['peak_height_m'] == b['summary']['peak_height_m']
    assert a['summary']['recovery_accel_scale_pct'] == a['summary']['recovery_accel_offset_mg'] == 0.
    assert '误差已关闭' in sampling_description(off)
    for f, g in zip(a['sensor_samples'], b['sensor_samples'], strict=True):
        for k in ('barometric_m','imu_acceleration_m_s2','inertial_skew_s','filtered_m'):
            assert f[k] == g[k]
    assert project_signature(off) == project_signature(ideal)
    assert project_signature(project(accel_scale_bias_pct=1.)) != project_signature(project())
    assert project_signature(project(accel_scale_error_pct=1.)) == project_signature(project())


@pytest.mark.parametrize('zero', [True, False])
@pytest.mark.parametrize('scale', [-3., 0., 3.])
def test_specific_force_then_local_gravity_and_stationary_zero(zero, scale):
    p = project(accel_pad_zero=zero, accel_scale_bias_pct=scale, accel_offset_mg=80.)
    pad = 9.793
    a = Accelerometer(p['recovery'], None, pad)
    correction = (scale/100*pad + .080*G0) if zero else 0.
    for az, g in ((0., pad), (22., 9.792), (-9.79, 9.79)):
        raw = (1.+scale/100)*(az+g)+.080*G0
        assert a.raw(az+g) == pytest.approx(raw)
        assert a.measure(az, g) == pytest.approx(raw-g-correction, abs=1e-12)


def test_fixed_calibration_cancels_only_known_device_error():
    p = project(accel_pad_zero=False, accel_scale_bias_pct=3., accel_offset_mg=-80.,
                accel_cal_scale_pct=3., accel_cal_offset_mg=-80.)
    a = Accelerometer(p['recovery'], None)
    assert a.measure(33.) == pytest.approx(33.)
    assert simulate(p, 111)['summary']['peak_height_m'] == simulate(project(), 111)['summary']['peak_height_m']
    p['recovery']['accel_scale_error_pct'] = 1.
    assert Accelerometer(p['recovery'], 111).effective_gain != 1.


def test_fixed_per_draw_independent_of_bias_clock_and_frame_noise():
    a = project(accel_scale_error_pct=3., accel_offset_error_mg=80.)
    b = project(accel_scale_error_pct=1., accel_offset_error_mg=50.)
    for seed in range(20):
        x, y = (Accelerometer(p['recovery'], seed) for p in (a, b))
        assert abs(x.scale_pct) <= 3. and abs(x.offset_mg) <= 80.
        assert x.scale_pct == pytest.approx(3*y.scale_pct)
        assert x.offset_mg == pytest.approx(y.offset_mg*1.6)
        assert x.bias == y.bias
        assert x.measure(0.) == y.measure(0.)
        assert x.measure(10.)-y.measure(10.) == pytest.approx(.1*(x.scale_pct-y.scale_pct))
    assert Accelerometer(a['recovery'], None).scale_pct == 0.
    sample = simulate(a, 401)
    assert len({row['accel_scale_pct'] for row in sample['sensor_samples']}) == 1
    assert sample['sensor_samples'][0]['accel_scale_pct'] == sample['summary']['recovery_accel_scale_pct']


def test_stationary_average_noise_is_not_redrawn_in_flight():
    x, y = [Accelerometer(project(accel_pad_samples=n)['recovery'], 188) for n in (25, 100)]
    assert x.pad_noise == pytest.approx(2.*y.pad_noise)
    assert x.pad_noise != 0.
    for _ in range(10):
        assert x.measure(11.)-y.measure(11.) == pytest.approx(-y.pad_noise)


@pytest.mark.parametrize('key,v', [('accel_errors_enabled',1),('accel_scale_error_pct',-1.),
    ('accel_offset_error_mg',-1.),('accel_scale_bias_pct',-100.),('accel_cal_scale_pct',-100.),
    ('accel_pad_samples',.5),('accel_pad_zero',1),('accel_offset_mg',float('nan'))])
def test_bad_config(key,v):
    with pytest.raises(ProjectError):
        validate_project(project(**{key:v}))


def test_six_faces_units_repetitions_signed_axis_and_raw_log(tmp_path):
    src = tmp_path/'six.csv'
    src.write_text('face,ax_g,ay_mg,az_m_s2\n'+''.join(
        f'{face},{.02+(face=="X+")*.99-(face=="X-")*.99},{10+(face=="+Y")*1020-(face=="-Y")*1020},'
        f'{G0*(-.08+(face=="+Z")*1.03-(face=="-Z")*1.03)}\n'
        for face in ('X+','X-','+Y','-Y','+Z','-Z','-Z')),encoding='utf-8')
    fit = read_six_faces(src)
    assert fit['samples']['-Z']==2
    for axis, scale, offset in [('X',-1.,20.),('Y',2.,10.),('Z',3.,-80.)]:
        assert fit['axes'][axis]['scale_pct']==pytest.approx(scale)
        assert fit['axes'][axis]['offset_mg']==pytest.approx(offset)
    attrs = axis_settings(fit, '-Z', corrected=True)
    assert attrs['accel_cal_offset_mg']==pytest.approx(80.)
    assert attrs['accel_cal_scale_pct']==pytest.approx(3.)
    assert axis_settings(fit, '+Z', corrected=False)['accel_cal_scale_pct']==0.
    with pytest.raises(ProjectError):
        axis_settings(fit, 'XY', corrected=True)
    log=tmp_path/'log.csv'
    log.write_text('time_s,pressure_pa,axial_specific_force_g\n0,100000,1.11\n.1,99990,2.14\n.2,99980,.08\n')
    c=dict(scale_pct=3.,offset_mg=80.)
    row=read_port_log(log,accel_calibration=c)
    assert row['acceleration_m_s2']==pytest.approx([G0,2*G0,0.])
    assert row['accel_calibration']==c
    assert 'accel_calibration' not in read_port_log(log)
    log.write_text(log.read_text().replace('axial_specific_force','vertical_acceleration'))
    with pytest.raises(ProjectError,match='去重力'):
        read_port_log(log,accel_calibration=c)
    with pytest.raises(ProjectError):
        correct_axial([1.], -100., 0.)


def test_six_face_rejects_missing_inverted_and_nonfinite(tmp_path):
    p=tmp_path/'s.csv'
    rows=['+X,1,0,0','-X,-1,0,0','+Y,0,1,0','-Y,0,-1,0','+Z,0,0,1','-Z,0,0,-1']
    for data in (rows[:-1],rows[:-1]+['-Z,0,0,nan'],rows[:-1]+['-Z,0,0,1'],rows+['bad,1,2,3']):
        p.write_text('face,ax_g,ay_g,az_g\n'+'\n'.join(data))
        with pytest.raises(ProjectError):
            read_six_faces(p)


def test_apogee_log_keeps_ideal_reference_while_showing_raw_measurement():
    base=project(mode='apogee',accel_scale_bias_pct=3.,accel_offset_mg=-30.)
    raw=simulate(base)
    for row in raw['sensor_samples']:
        assert row['raw_axial_specific_force_m_s2']==pytest.approx(row['axial_specific_force_m_s2']*1.03-.03*G0)
    base['recovery']['accel_errors_enabled']=False
    clean=simulate(base)
    assert 'raw_axial_specific_force_m_s2' not in clean['sensor_samples'][0]
    assert raw['summary']['peak_height_m']==clean['summary']['peak_height_m']


def test_dispersion_and_export_report_actual_per_device_draws(tmp_path):
    from rocket.dispersion import run_dispersion
    from rocket.dispersion_report import export_dispersion
    p=project(accel_scale_error_pct=3.,accel_offset_error_mg=50.,accel_pad_zero=False)
    d=run_dispersion(p,dict(p['montecarlo'],trials=4,workers=1,auto_stop=False))
    report=export_dispersion(d,tmp_path)
    assert '静态零偏' in report.read_text(encoding='utf-8')
    with (tmp_path/'trials.csv').open(encoding='utf-8-sig') as f:
        rows=list(csv.DictReader(f))
    assert len({r['recovery_accel_scale_pct'] for r in rows})==4
    for r,t in zip(rows,d['trials'],strict=True):
        assert float(r['recovery_accel_scale_pct'])==t['recovery_accel_scale_pct']
        assert r['recovery_accel_pad_zero']=='False'
