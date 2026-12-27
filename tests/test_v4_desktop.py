"""Desktop mass accounting, including measured-mass reconciliation without a display."""
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from rocket.analysis import analyze
from rocket.motor import build_motor
from rocket.project import load_project
from rocket.separation_ui import MeasuredMassWindow, _configuration, _masses_g, mass_description


class DesktopMassTests(unittest.TestCase):
    def test_liftoff_mass_counts_each_loaded_booster_once(self):
        for name, count in [('山谷两级与六自由度', 1), ('山谷三级与分段回收', 2)]:
            with self.subTest(name=name):
                p = load_project(Path(__file__).resolve().parents[1] / 'examples' / (name + '.json'))
                mass = analyze(p, build_motor(p))['initial_mass_kg'] * 1000
                self.assertAlmostEqual(sum(_masses_g(p)), mass)
                self.assertIn(f'起飞质量 {mass:.7g} g', mass_description(p))
                self.assertIn(f'{count} 个助推级', mass_description(p))
                self.assertIn(f'起飞质量 {mass:.7g} g', _configuration(p))
                form = SimpleNamespace(project=p, choice=Mock(), target=Mock(), selected=Mock(),
                                       preview=Mock(), apply_button=Mock())
                form.choice.current.return_value = 0
                form.target.get.return_value = str(mass + 10)
                MeasuredMassWindow.update_preview(form)
                self.assertAlmostEqual(float(form.mass_g), p['body']['parts'][0]['mass_kg'] * 1000 + 10)
                form.apply_button.state.assert_called_with(['!disabled'])
                form.target.get.return_value = str(mass - p['body']['parts'][0]['mass_kg'] * 1000 - .1)
                MeasuredMassWindow.update_preview(form)
                form.apply_button.state.assert_called_with(['disabled'])
