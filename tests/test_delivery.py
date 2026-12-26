import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from rocket.project import default_project, load_project
from rocket.pipeline import run_project
from rocket.report import export_report


class DeliveryTests(unittest.TestCase):
    def test_split_report_exports_independent_tracks_and_labels_the_primary_peak(self):
        from rocket.report import make_figure, report_events, summary_text
        project = default_project()
        project['recovery'].update(mode='ascent_altitude', deploy_altitude_m=90., delay_s=.1,
                                   inflation_time_s=.1, area_m2=.03)
        project['separation'].update(enabled=True, layout='split', payload_mass_kg=.025,
                                     glide_m_s=.8, heading_deg=90., canopy_speed_m_s=3.,
                                     line_limit_n=1., target_m=100.)
        result = run_project(project, compare_models=False)
        summary = summary_text(result)
        for label in ('分离开伞 · 箭体最高点', '下段最高高度', '首伞指令 · 上升定高',
                      '伞包出舱空速', '伞绳载荷余量', '【超限】', '独立上段', '滑翔机'):
            self.assertIn(label, summary)
        # A due-east glide has negligible cross-track noise. Keep a square
        # ground view even when all bodies travel along a coordinate axis.
        figure = make_figure(result, 'separation')
        ground = figure.axes[1]
        x1, x2 = ground.get_xlim()
        y1, y2 = ground.get_ylim()
        self.assertAlmostEqual(x2-x1, y2-y1)
        self.assertGreater(x2-x1, 1.)
        figure.clear()
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            html = export_report(result, folder).read_text(encoding='utf-8')
            for label in ('上段最高点', '下段最高点', '上段落地', '下段落地', '滑翔机落地'):
                self.assertIn(label, html)
            with (folder/'events.csv').open(encoding='utf-8-sig', newline='') as stream:
                events = list(csv.DictReader(stream))
            self.assertEqual(list(events[0]), list(result['flight']['events'][0]))
            times = [float(row['time_s']) for row in events]
            self.assertEqual(times, sorted(times))
            self.assertEqual(len(events), len(result['flight']['events']) + 4)
            by_name = {row['event']: row for row in events}
            self.assertIn('separation.png', html)
            self.assertGreater((folder/'separation.png').stat().st_size, 10000)
            for name in ('upper', 'payload'):
                self.assertIn(name+'.csv', html)
                with (folder/(name+'.csv')).open(encoding='utf-8-sig', newline='') as stream:
                    rows = list(csv.DictReader(stream))
                child = result['flight'][name]
                for event in ('apogee', 'landing'):
                    row = by_name[name+'_'+event]
                    self.assertEqual(float(row['time_s']), child[event+'_time_s'])
                    self.assertAlmostEqual(float(row['altitude_m']), child['apogee_m'] if event=='apogee' else 0.)
                self.assertEqual(float(rows[0]['time_s']), child['release_time_s'])
                self.assertEqual(float(rows[-1]['time_s']), child['landing_time_s'])
                self.assertAlmostEqual(float(rows[-1]['altitude_m']), 0.)
                self.assertEqual(len(rows), len(child['samples']))
        project['recovery'].update(deploy_altitude_m=1000., fallback_s=0.)
        missed = run_project(project, compare_models=False)['flight']
        self.assertEqual(report_events(missed), missed['events'])

    def test_headless_monte_carlo_cli_runs_spawn_workers_and_exports_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / '散布 report'
            config = Path(directory) / 'config.json'
            config.write_text(json.dumps({'seed': 88, 'latitude_deg': 30,
                                          'longitude_deg': 120}), encoding='utf-8')
            process = subprocess.run([sys.executable, 'app.py', '--monte-carlo', '4',
                                      '--workers', '2', '--mc-config', str(config), '--export', str(out)],
                                     capture_output=True, timeout=45)
            self.assertEqual(process.returncode, 0, process.stderr.decode('utf-8', errors='replace'))
            saved = json.loads((out/'result.json').read_text(encoding='utf-8'))
            self.assertEqual(saved['completed'], 4)
            self.assertEqual(saved['workers'], 2)
            self.assertEqual(saved['config']['seed'], 88)
            self.assertEqual(saved['config']['numerical_preset'], 'fixed')
            self.assertEqual(saved['summary']['grid_check']['sampled'], 1)
            self.assertEqual(sum(r['status']=='landed' for r in saved['trials']),4)
            self.assertEqual(saved['summary']['validity']['assessed'],4)
            self.assertEqual(saved['summary']['counts']['valid_landings'],sum(r['assessment']['model_valid'] for r in saved['trials']))
            self.assertIn('离轨攻角',(out/'report.html').read_text(encoding='utf-8'))
            with (out/'trials.csv').open(encoding='utf-8-sig') as stream:
                header=next(csv.reader(stream))
            self.assertTrue({'rail_exit_alpha_deg','rail_exit_wind_speed_ratio','launch_flags'}<=set(header))
            self.assertTrue((out/'landing.geojson').is_file())
            self.assertTrue((out/'map.html').is_file())

    def test_desktop_import_does_not_load_the_plotting_or_solver_libraries(self):
        startup = "import sys; import rocket.gui; print('matplotlib' in sys.modules, 'scipy' in sys.modules)"
        process = subprocess.run([sys.executable, '-c', startup], capture_output=True, text=True, check=True)
        self.assertEqual(process.stdout.strip(), 'False False')

    def test_source_notes_are_optional_and_excluded_from_exports(self):
        project = default_project()
        project['motor'].pop('source', None)
        project['structure'].pop('source', None)
        clean = run_project(project)
        project['motor']['source'] = 'LEGACY_MOTOR_SOURCE'
        project['structure']['source'] = 'LEGACY_STRUCTURE_SOURCE'
        old = run_project(project)
        self.assertEqual(clean['flight']['summary'], old['flight']['summary'])
        with tempfile.TemporaryDirectory() as d:
            export_report(old, d)
            for name in ('report.html', 'project.json', 'result.json'):
                contents = (Path(d)/name).read_text(encoding='utf-8')
                self.assertNotIn('数据来源', contents)
                self.assertNotIn('LEGACY_MOTOR_SOURCE', contents)
                self.assertNotIn('LEGACY_STRUCTURE_SOURCE', contents)
            self.assertEqual(load_project(Path(d)/'project.json'), clean['project'])

    def test_report_contains_real_snapshot_and_offline_assets(self):
        p = default_project()
        p['name'] = '<中文项目>'
        result = run_project(p)
        p['body']['diameter_m'] = 99  # Subsequent mutation must not alter this run.
        with tempfile.TemporaryDirectory() as d:
            path = export_report(result, d)
            text = path.read_text(encoding='utf-8')
            self.assertIn('&lt;中文项目&gt;', text)
            self.assertNotIn('<中文项目>', text)
            self.assertIn('flight.png', text)
            self.assertGreater((Path(d)/'flight.png').stat().st_size, 10000)
            saved = load_project(Path(d)/'project.json')
            self.assertEqual(saved['body']['diameter_m'], .05)
            again = run_project(saved)
            self.assertAlmostEqual(again['flight']['summary']['apogee_m'], result['flight']['summary']['apogee_m'])
            with open(Path(d)/'flight.csv', encoding='utf-8-sig', newline='') as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(float(rows[-1]['altitude_m']), 0)
            self.assertEqual(json.loads((Path(d)/'result.json').read_text(encoding='utf-8'))['flight']['status'], 'landed')


if __name__ == '__main__':
    unittest.main()
