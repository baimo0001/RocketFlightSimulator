import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from rocket.pipeline import run_project
from rocket.project import load_project
from rocket.replay import export_replay, open_replay, replay_data
from rocket.report import export_report


class ReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        project = load_project(Path(__file__).parents[1] / 'examples' / '山谷两级与六自由度.json')
        cls.result = run_project(project, compare_models=False)

    def test_rigid_terrain_and_booster(self):
        data = replay_data(self.result)
        main, booster = data['tracks'][:2]
        self.assertTrue(data['terrain'] and data['rigid'])
        self.assertAlmostEqual(math.hypot(*main['frames'][0][9:]), 1)
        self.assertAlmostEqual(main['frames'][-1][5], 0, places=5)
        events = {key: t for t, _, key in data['events']}
        self.assertEqual(events['stage_1_separation'], booster['frames'][0][0])
        self.assertEqual(events['stage_1_landing'], booster['frames'][-1][0])
        self.assertLess(events['stage_1_separation'], events['stage_2_ignition'])
        self.assertTrue(all(a[0] <= b[0] for a, b in zip(data['events'], data['events'][1:], strict=False)))
        # Compare the display grid to the same ENU datum as the solver.
        from rocket.terrain import Terrain
        p = self.result['project']
        ground = Terrain(p['terrain'], p['launch']['altitude_m'])
        grid = data['grid']
        for y, row in zip(grid['y'], grid['z'], strict=True):
            for x, z in zip(grid['x'], row, strict=True):
                offset = self.result['flight']['summary']['launch_cg_height_m']
                self.assertAlmostEqual(ground.height(x, y)-offset, z, places=4)

    def test_minimal_nonrigid_and_escaped_data(self):
        attack = '</script><script>alert(1)</script>'
        result = dict(project={'name': 'Private name', 'notes': 'Private notes'},
                      flight=dict(status=attack, events=[], samples=[dict(
                          time_s=0, altitude_m=0, velocity_m_s=0)]))
        with TemporaryDirectory() as directory:
            text = export_replay(result, Path(directory)/'replay.html').read_text(encoding='utf-8')
        self.assertNotIn('Private', text)
        self.assertNotIn(attack, text)
        data = json.loads(text.split('id="data">')[1].split('</script>')[0])
        self.assertEqual(data['status'], attack)
        self.assertFalse(data['rigid'] or data['terrain'])
        self.assertEqual(max(map(max, data['grid']['z'])), 0)

    def test_report_links_to_standalone_file(self):
        with TemporaryDirectory() as directory:
            report = export_report(self.result, directory)
            self.assertIn('href="replay.html"', report.read_text(encoding='utf-8'))
            replay = (report.parent / 'replay.html').read_text(encoding='utf-8')
            self.assertNotIn('__FLIGHT_DATA__', replay)
            self.assertNotIn('<script src', replay)
            self.assertIn('第 1 级分离', replay)

    def test_open_local_file(self):
        with TemporaryDirectory() as directory, \
                patch('rocket.replay.tempfile.mkdtemp', return_value=directory), \
                patch('rocket.replay.webbrowser.open', return_value=True) as browser:
            target = open_replay(self.result)
            self.assertTrue(target.is_file())
            browser.assert_called_once_with(target.as_uri())


if __name__ == '__main__':
    unittest.main()
