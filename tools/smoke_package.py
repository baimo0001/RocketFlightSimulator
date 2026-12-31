"""Start the extracted desktop bundle and verify the sample reports."""

import argparse
import csv
import json
import math
from pathlib import Path
import plistlib
import re
import subprocess
import sys
import tempfile
from time import monotonic
import zipfile


def check_multistage_report(folder, flight):
    """Check the files emitted by the extracted application, not source-only imports."""
    names = ['flight', 'booster_1', 'booster_2', 'upper', 'payload']
    parts = [flight, *flight['boosters'], flight['upper'], flight['payload']]
    assert len(parts) == 5 and len(flight['separation_checks']) == 3
    for name, part in zip(names, parts, strict=True):
        assert part['status'] == 'landed'
        assert part['calc_path'] == 'compiled', f'{name} did not use the bundled rigid-body extension'
        assert part.get('summary', part)['degrees_of_freedom'] == 6
        with (folder / (name + '.csv')).open(encoding='utf-8-sig', newline='') as stream:
            rows = list(csv.DictReader(stream))
        assert len(rows) == len(part['samples']) > 1
        assert all(abs(math.hypot(*(float(r[k]) for k in ('qw', 'qx', 'qy', 'qz')))-1.) < 1.e-10 for r in rows)
        assert abs(float(rows[-1]['altitude_m']) - float(rows[-1]['ground_m'])) < 1.e-6
    first, second, _ = flight['stage_history']
    assert first['separation_time_s'] < second['ignition_time_s'] < first['burnout_time_s']
    assert abs(first['detached_impulse_ns'] - .65) < 1.e-9
    assert flight['boosters'][0]['deployment_time_s'] == first['burnout_time_s']
    assert all((folder / name).is_file() for name in ('separation_checks.csv', 'stage_history.csv', 'replay.html'))
    for part, expected in ((flight, 10.8), (flight['boosters'][0], 6.5)):
        sample = min(part['samples'], key=lambda s: abs(s['time_s']-.7))
        assert abs(sample['time_s']-.7) < 1.e-10 and abs(sample['thrust_n']-expected) < 1.e-8
    print('Five rigid tracks, concurrent thrust, recovery interlock and terrain contacts passed', flush=True)


def check_imu(executable, examples, scratch):
    demo = examples / '飞控核对'
    report = Path(scratch) / '合成飞控核对'
    subprocess.run([executable, '--project', demo / '六自由度单级.json', '--run', '--flight-log',
                    demo / '合成飞控.csv', '--export', report], cwd=scratch, check=True, timeout=120)
    result = json.loads((report / 'result.json').read_bytes())
    assert result['flight']['calc_path'] == 'compiled'
    log = result['flight_log']
    summary = log['summary']
    assert summary['samples'] == len(log['aligned']) > 300
    offset = summary['log_trigger_s'] - summary['simulation_trigger_s']
    assert abs(offset - 12.) < 1.e-8 and abs(summary['rmse_roll_rad_s'] - .02) < 2.e-7
    assert summary['landing_error_m'] is None
    assert 'flight_log.png' in (report / 'report.html').read_text(encoding='utf-8')
    assert all((report / name).stat().st_size > 500 for name in ('flight_log.csv', 'flight_log.png'))
    assert log['diagnosis']['status'] == 'ok' and not log['diagnosis']['power_deficit']
    injected = Path(scratch) / '动力与滑行分解'
    subprocess.run([executable, '--project', demo / '误差分解示例.json', '--run', '--flight-log',
                    demo / '合成偏差.csv', '--export', injected], cwd=scratch, check=True, timeout=120)
    d = json.loads((injected / 'result.json').read_bytes())['flight_log']['diagnosis']
    assert d['status'] == 'ok' and d['power_deficit'] and d['pressure_available']
    assert abs(d['equivalent_gap_pct'] - 20) <= 2 and abs(d['cda_difference_pct'] - 25) <= 5
    assert '近竖直速度增量' in (injected / 'report.html').read_text(encoding='utf8')
    batch = Path(scratch) / '同批试车'
    subprocess.run([executable, '--project', demo / '六自由度单级.json', '--thrust-batch',
                    examples / '试车批次/batch.json', '--export', batch], cwd=scratch, check=True, timeout=120)
    imported = json.loads((batch / 'batch.json').read_bytes())
    assert imported['synthetic'] and len(imported['tests']) == 3 and len(imported['scenarios']) == 2
    assert all(len(s['trials']) == 6 and s['peak_p05_p50_p95_m'] for s in imported['scenarios'])
    assert '平均推力' in (batch / 'report.html').read_text(encoding='utf8') and (batch / 'mean_curve.csv').is_file()
    print('Packaged diagnosis and synthetic HX711 batch passed', flush=True)
    # Remove four seconds around the peak. Both sides remain in the log.
    gap = Path(scratch) / '峰顶缺测.csv'
    partial = Path(scratch) / '无峰顶核对'
    with (demo / '合成飞控.csv').open(encoding='utf-8-sig', newline='') as src, \
            gap.open('w', encoding='utf-8', newline='') as dest:
        reader, writer = csv.reader(src), csv.writer(dest)
        writer.writerow(next(reader))
        writer.writerows(row for row in reader if not 5 < float(row[0]) - summary['log_trigger_s'] < 9)
    subprocess.run([executable, '--project', demo / '六自由度单级.json', '--run', '--flight-log',
                    gap, '--export', partial], cwd=scratch, check=True, timeout=120)
    missing = json.loads((partial / 'result.json').read_bytes())['flight_log']
    assert missing['diagnosis']['status'] == 'unavailable'
    assert not missing['aligned'] and missing['summary']['apogee_absolute_pct'] is None
    assert any('峰顶附近' in warning for warning in missing['warnings'])
    assert not any((partial / filename).exists() for filename in ('flight_log.csv', 'flight_log.png'))
    html = (partial / 'report.html').read_text(encoding='utf-8')
    assert '峰顶附近' in html and '峰高绝对百分误差 —' in html and 'flight_log.png' not in html
    print('Missing peak suppressed in both the report and the exported data', flush=True)
    collision = Path(scratch) / '原始飞控'
    collision.mkdir()
    source = collision / 'flight_log.csv'
    source.write_bytes((demo / '合成飞控.csv').read_bytes())
    failed = subprocess.run([executable, '--project', demo / '六自由度单级.json', '--run', '--flight-log',
                             source, '--export', collision], cwd=scratch, timeout=120)
    assert failed.returncode == 1 and list(collision.iterdir()) == [source]
    assert source.read_bytes() == (demo / '合成飞控.csv').read_bytes()
    print('Six-channel log, clock alignment, native export and raw data protection passed', flush=True)


def smoke(archive):
    version_match = re.search(r'-v(\d+\.\d+\.\d+(?:\.dev\d+|rc[1-9]\d*)?)\.zip$', archive.name)
    assert version_match, f'Missing package version: {archive.name}'
    expected_version = version_match.group(1)
    with tempfile.TemporaryDirectory(prefix='RocketFlightSimulator-') as scratch:
        extracted = Path(scratch) / '便携包 测试'
        extracted.mkdir()
        if sys.platform == 'darwin':
            subprocess.run(['ditto', '-x', '-k', str(archive), str(extracted)], check=True)
            app = extracted / 'RocketFlightSimulator.app'
            executable = app / 'Contents' / 'MacOS' / 'RocketFlightSimulator'
            examples = app / 'Contents' / 'Resources' / 'examples'
            with (app / 'Contents' / 'Info.plist').open('rb') as stream:
                info = plistlib.load(stream)
            for key in ('CFBundleName','CFBundleDisplayName','CFBundleExecutable'):
                assert info[key] == 'RocketFlightSimulator', (key,info)
            assert info['CFBundleShortVersionString'] == re.split(r'\.dev|rc', expected_version)[0], info
            assert info['CFBundleVersion'] == expected_version.replace('.dev','d').replace('rc','fc'), info
            assert info.get('RFSVersion', info['CFBundleVersion']) == expected_version, info
            subprocess.run(['codesign', '--verify', '--deep', '--strict', str(app)], check=True)
        elif sys.platform == 'win32':
            with zipfile.ZipFile(archive) as bundle:
                bundle.extractall(extracted)
            executable = extracted / 'RocketFlightSimulator' / 'RocketFlightSimulator.exe'
            examples = executable.parent / '_internal' / 'examples'
        else:
            raise SystemExit('This smoke test requires the packaged application’s operating system.')
        assert executable.is_file(), f'Missing application executable: {executable}'
        source_root = Path(__file__).resolve().parents[1]
        resources = examples.parent
        sys.path.insert(0, str(source_root))
        from tools.ci.bundle_docs import MANUALS, rendered
        documents = ['LICENSE','THIRD_PARTY_NOTICES.md', *sorted(MANUALS)]
        assert not (resources/'docs/validation').exists()
        schema = Path('rocket/assets/flight-card.schema.json')
        assert (resources/schema).read_bytes() == (source_root/schema).read_bytes()
        if sys.platform == 'win32':
            assert (executable.parent/schema).read_bytes() == (source_root/schema).read_bytes()
        subprocess.run([str(executable), '--check-card', str(examples/'flight_cards/T2.json')],
                       check=True, cwd=scratch, timeout=60)
        for relative in documents:
            expected = rendered(relative) if relative in MANUALS else (source_root/relative).read_text(encoding='utf-8-sig')
            assert (resources/relative).read_text(encoding='utf-8-sig') == expected, f'Stale bundled document: {relative}'
            if sys.platform == 'win32':
                external = executable.parent/('使用说明.md' if relative=='README.md' else relative)
                assert external.read_text(encoding='utf-8-sig') == expected, f'Stale portable document: {relative}'
        print(f'{archive.name}: canonical documents, changelog and license passed',flush=True)

        for index, name in enumerate(('教学演示', '内弹道演示', '半椭圆双伞', '抛物线收缩段')):
            output = Path(scratch) / name
            arguments = ('--project', str(examples / f'{name}.json'),
                         '--smoke-test', str(output), '--smoke-no-screenshots')
            if index == 0:
                arguments += ('--drag-model','geometry')
            command = [str(executable), *arguments]
            if sys.platform == 'darwin' and index == 0:
                command = ['open', '-W', '-n', str(app), '--args', *arguments]
            started = monotonic()
            subprocess.run(command, check=True, cwd=scratch, timeout=120)
            error = output / 'error.txt'
            if error.is_file():
                raise AssertionError(error.read_text(encoding='utf-8'))
            status = json.loads((output / 'smoke.json').read_text(encoding='utf-8'))
            ready_s = status['window_ready_at'] - started
            assert 0. < ready_s < 120., ready_s
            print(f'Window ready / {name}: {ready_s:.4f} s', flush=True)
            assert status['application']=='RocketFlightSimulator' and status['title'].endswith(' - RocketFlightSimulator')
            assert status['ok'] and status['plots'] == ['flight', 'motor', 'stability', 'aerodynamics'], status
            assert status['status'] == 'landed' and status['summary']['apogee_m'] > 0, status
            assert (output / 'report' / 'report.html').stat().st_size > 0
            flight_json=json.loads((output/'report'/'result.json').read_text(encoding='utf-8'))['flight']
            assert 'RocketFlightSimulator' in (output/'report'/'report.html').read_text(encoding='utf-8')
            assert 'assessment' in flight_json and 'rail_exit_alpha_deg' in flight_json['summary']
            html = (output/'report'/'report.html').read_text(encoding='utf-8')
            assert '模型有效性与发射条件' in html and '模型敏感度' in html
            assert '粗步长预览' not in html and '召回率' not in html
            info = flight_json['assessment']['risk']
            assert info['kind']=='model_sensitivity' and info.get('reason')!='pending'
            expected={'flight.png','motor.png','stability.png','aerodynamics.png'}
            assert expected <= {path.name for path in (output/'report').glob('*.png')}
            with (output/'report'/'aerodynamics.csv').open(encoding='utf-8-sig',newline='') as stream:
                aero=list(csv.DictReader(stream))
            assert len(aero)>10 and {'mach','reynolds','cd_model','cd_effective'} <= set(aero[0])
            saved_curve = (output / 'curve.svg').read_text(encoding='utf-8')
            assert '<svg' in saved_curve[:1024] and '高度 / m' in saved_curve
            print(f'{archive.name} / {name}: GUI, four charts and aerodynamic report passed', flush=True)

        check_imu(executable, examples, scratch)

        # Exercise all four input formats with the extracted program's reader and writer.
        from rocket.project import load_project
        for schema_id, source in enumerate((examples/'内弹道演示.json',
                                            examples/'end_to_end/project_A.json',
                                            examples/'半椭圆双伞.json',
                                            examples/'三级飞行与脱离级余推.json'), 1):
            original = source.read_bytes()
            assert json.loads(original)['schema_version'] == schema_id
            expected_project = load_project(source)
            flights = []
            current = source
            for pass_id in (1, 2):
                target = Path(scratch) / f'格式{schema_id}-第{pass_id}次'
                subprocess.run([str(executable), '--project', str(current), '--run', '--export', str(target)],
                               cwd=scratch, check=True, timeout=120)
                current = target/'project.json'
                payload = json.loads((target/'result.json').read_bytes())
                assert payload['project'] == load_project(current) == expected_project
                assert payload['version'] == expected_version
                if schema_id == 4:
                    check_multistage_report(target, payload['flight'])
                flights.append(payload['flight'])
            assert original == source.read_bytes() and flights[0] == flights[1]
            print(f'{archive.name}: schema {schema_id} migration and full replay passed', flush=True)

        # A synthetic trace from the packaged geometry run exercises the new
        # CSV/filter/root-finding imports, project persistence and report path.
        calibration=Path(scratch)/'标定报告'
        subprocess.run([str(executable),'--project',str(examples/'教学演示.json'),
                        '--drag-model','geometry','--calibrate',str(Path(scratch)/'教学演示'/'report'/'flight.csv'),
                        '--launch-time','0','--altitude-offset','0','--median-window','1',
                        '--export',str(calibration)],cwd=scratch,check=True,timeout=120)
        calibrated=json.loads((calibration/'result.json').read_text(encoding='utf-8'))
        assert abs(calibrated['calibration']['fitted_k']-1.)<.01
        assert (calibration/'comparison.csv').is_file() and (calibration/'calibration.png').is_file()
        assert calibrated['project']['flight_calibration']['raw_record']['source_sha256']
        print(f'{archive.name}: packaged geometry-to-altimeter calibration and overlay passed',flush=True)

        # Reopening a calibrated file must not request the dense solver from 1.6.
        for profile in ('legacy16', 'openrocket23'):
            project = calibrated['project']
            project['attitude'].update(physics=profile, mode='B')
            path = Path(scratch) / (profile+'.json')
            path.write_text(json.dumps(project, ensure_ascii=False), encoding='utf-8')
            target = Path(scratch) / profile
            subprocess.run([str(executable), '--project', str(path), '--run', '--export', str(target)],
                           cwd=scratch, check=True, timeout=120)
            replay = json.loads((target/'result.json').read_text(encoding='utf-8'))
            assert replay['flight']['status'] == 'landed' and replay['flight']['physics'] == profile
            assert replay['project']['flight_calibration'] == project['flight_calibration']
            assert 'calibration' not in replay
            if profile == 'openrocket23':
                from rocket.error_warnings import compatibility_notice
                html = (target/'report.html').read_text(encoding='utf-8')
                notice = compatibility_notice(project)
                assert notice and notice in html and '回收计时开始' in html
                assert replay['flight']['assessment']['model_sensitivity'] in ('high','low')
        print(f'{archive.name}: stored calibration retained in both replay profiles', flush=True)

        public_data = examples/'end_to_end'
        public_output = Path(scratch)/'公开合成示例'
        subprocess.run([str(executable),'--project',str(public_data/'project_A.json'),
            '--thrust-csv',str(public_data/'hx711_synthetic.csv'),'--thrust-segment','1','--thrust-zero','.25',
            '--thrust-threshold','.1','--calibrate',str(public_data/'altimeter_A.csv'),
            '--time-column','time_s','--altitude-column','altitude_m','--time-unit','s','--altitude-unit','m',
            '--launch-time','2','--altitude-offset','100','--median-window','5','--export',str(public_output)],
            cwd=scratch,check=True,timeout=120)
        public_result=json.loads((public_output/'result.json').read_text(encoding='utf-8'))
        assert abs(public_result['calibration']['fitted_k']-1.3)<.01
        assert len(public_result['project']['motor']['measurement']['raw_samples'])>300
        public_mc=Path(scratch)/'公开合成散布'
        subprocess.run([str(executable),'--project',str(public_output/'project.json'),'--monte-carlo','8','--workers','2',
            '--mc-config',str(public_data/'dispersion.json'),'--export',str(public_mc)],cwd=scratch,check=True,timeout=120)
        public_dispersion=json.loads((public_mc/'result.json').read_text(encoding='utf-8'))
        assert sum(r['status']=='landed' for r in public_dispersion['trials'])==8
        assert public_dispersion['summary']['validity']['assessed']==8
        assert all(row['assessment']['risk']['kind']=='model_sensitivity'
                   for row in public_dispersion['trials'])
        assert public_dispersion['summary']['counts']['valid_landings']>0
        assert public_dispersion['summary']['all_landings']['count']==8
        assert '有效样本比例' in (public_mc/'report.html').read_text(encoding='utf-8')
        assert public_dispersion['project']['body']['drag_scale']==public_result['project']['body']['drag_scale']
        print(f'{archive.name}: public HX711 import, synthetic calibration and calibrated dispersion passed',flush=True)

        # The windowed frozen executable must route spawn child arguments via
        # freeze_support, without recursively starting a GUI or parsing them.
        config = Path(scratch) / 'dispersion-config.json'
        config.write_text(json.dumps({'latitude_deg': 30., 'longitude_deg': 120., 'compare_models': True}), encoding='utf-8')
        runs = []
        for workers in (1, 2):
            output = Path(scratch) / f'落点报告-{workers}'
            subprocess.run([str(executable), '--monte-carlo', '6', '--seed', '77', '--workers', str(workers),
                            '--mc-config', str(config), '--export', str(output)],
                           cwd=scratch, check=True, timeout=120)
            result = json.loads((output/'result.json').read_text(encoding='utf-8'))
            assert result['version'] == expected_version, result.get('version')
            assert result['completed'] == 6 and sum(r['status']=='landed' for r in result['trials']) == 6, result
            assert result['summary']['validity']['assessed']==6
            assert result['summary']['counts']['valid_landings']==sum(r['assessment']['model_valid'] for r in result['trials'])
            assert '按离轨攻角分组的模型敏感度提示' in (output/'report.html').read_text(encoding='utf-8')
            rates = result['summary']['model_notice_rates']
            assert rates[0]['n']==sum(b['n'] for b in rates[1:])==6
            assert rates[0]['any']['assessed']==6
            with (output/'model_sensitivity_by_angle.csv').open(encoding='utf-8-sig', newline='') as f:
                notices=list(csv.DictReader(f))
            assert len(notices)==5*len(rates)
            for row in notices:
                layer=next(b for b in rates if b['band']==row['exit_angle_band'])
                v=layer[row['comparison']]
                assert [int(row[k]) for k in ('notices','assessed','unassessed')]==[
                    v['hits'],v['assessed'],v['unassessed']]
                assert (float(row['notice_rate']) if row['notice_rate'] else None)==v['rate']
            assert (output/'map.html').is_file() and (output/'landing.geojson').is_file()
            assert len(list(output.glob('dispersion_*.png'))) == 3
            runs.append(result['trials'])
        assert runs[0] == runs[1], 'Seed replay changed with frozen process count'
        from rocket.project import default_project, save_project
        from tools.ci.recovery_grid import regression
        light = Path(scratch) / '瞬时开伞.json'
        save_project(regression(.5), light)
        replay_dir = Path(scratch) / '整次回退'
        subprocess.run([str(executable), '--project', str(light), '--preset', 'fixed',
                        '--run', '--export', str(replay_dir)], cwd=scratch, check=True, timeout=120)
        recovered = json.loads((replay_dir/'result.json').read_bytes())['flight']
        assert recovered['status'] == 'landed' and recovered['fixed_fallback']
        assert recovered['solver_id'] == 'LSODA' and not recovered['state_dependent']
        assert abs(recovered['summary']['apogee_m'] - 31.22611126) < .001
        assert abs(recovered['summary']['flight_time_s'] - 22.67593550) <= .001
        assert '整次回退 LSODA' in (replay_dir/'report.html').read_text(encoding='utf-8')
        print(f'{archive.name}: instantaneous deployment replay and visible LSODA fallback passed',flush=True)
        short = default_project()
        short['launch']['rail_length_m'] = 0.
        short['wind'].update(mode='power', speed_m_s=3., gust_enabled=True)
        project_path = Path(scratch) / '短导轨.json'
        save_project(short, project_path)
        checked = Path(scratch) / '近地风与半步自检'
        subprocess.run([str(executable), '--project', str(project_path), '--preset', 'fixed',
                        '--monte-carlo', '2', '--seed', '37', '--workers', '2',
                        '--mc-config', str(config), '--export', str(checked)],
                       cwd=scratch, check=True, timeout=120)
        summary = json.loads((checked/'result.json').read_bytes())['summary']
        assert summary['grid_check']['compared'] == 1 and summary['grid_check']['status'] == 'ok', summary
        assert summary['near_ground']['assessed'] == 2 and summary['near_ground']['median_m'] > 0
        html = (checked/'report.html').read_text(encoding='utf-8')
        assert '固定网格 h/2 自检' in html and '近地风剖面' in html
        assert summary['reference_check']['status'] == 'unassessed'
        assert 'LSODA 参考抽检' in html
        audit = Path(scratch) / '跨求解器抽检'
        subprocess.run([str(executable), '--monte-carlo', '500', '--seed', '37',
                        '--workers', '2', '--export', str(audit)], cwd=scratch,check=True,timeout=240)
        report = json.loads((audit/'result.json').read_bytes())
        assert report['config']['numerical_preset'] == 'fixed'
        assert report['summary']['grid_check']['fixed_trials'] == 500
        assert report['summary']['reference_check']['settings']['rtol'] == 1e-11
        assert report['summary']['reference_check']['settings']['max_step_s'] == .002
        assert report['summary']['reference_check']['compared'] == 1
        assert report['summary']['grid_check']['compared'] == 5
        with (audit/'trials.csv').open(encoding='utf-8-sig', newline='') as stream:
            assert sum(bool(r['reference_check_horizontal_mm']) for r in csv.DictReader(stream)) == 1
        print(f'{archive.name}: fixed-grid self-check and short-rail comparison passed', flush=True)
        config.write_text(json.dumps(dict(damping_uncertainty=True, attitude_mode='B')), encoding='utf-8')
        mixed = Path(scratch) / '气动阻尼混合'
        subprocess.run([str(executable), '--monte-carlo', '12', '--seed', '77', '--workers', '2',
                        '--mc-config', str(config), '--export', str(mixed)],
                       cwd=scratch, check=True, timeout=120)
        groups = json.loads((mixed/'result.json').read_text(encoding='utf-8'))['summary']['damping_groups']
        with (mixed/'trials.csv').open(encoding='utf-8-sig', newline='') as f:
            choices = [r['aero_damping'] for r in csv.DictReader(f)]
        assert len(choices) == 12 and set(choices) == {'linear', 'reference'}
        assert all(groups[k]['count'] == choices.count(k) for k in groups)
        assert '气动阻尼' in (mixed/'report.html').read_text(encoding='utf-8')
        print(f'{archive.name}: damping groups match the exported trial table', flush=True)
        gui = Path(scratch) / '散布窗口'
        subprocess.run([str(executable), '--smoke-dispersion', str(gui)],
                       cwd=scratch, check=True, timeout=120)
        assert not (gui/'error.txt').exists(), (gui/'error.txt').read_text(encoding='utf-8')
        state = json.loads((gui/'smoke.json').read_text(encoding='utf-8'))
        assert 0 < state['cancelled_rows'] < 500 and state['seed'] == 321, state
        print(f"{archive.name}: cancelled after {state['cancelled_rows']} completed trials, reran successfully", flush=True)
        assert state['ok'] and state['workers'] == 2 and state['completed'] == 6, state
        assert state['version'] == expected_version, state.get('version')
        assert state['plots'] == ['dispersion_scatter', 'dispersion_deployment', 'dispersion_sensitivity'], state
        print(f'{archive.name}: runtime version {expected_version} passed', flush=True)
        print(f'{archive.name}: frozen Monte Carlo, seed replay, GUI three plots and geographic report passed', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('archive', type=Path)
    smoke(parser.parse_args().archive.resolve())
