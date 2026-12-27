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

    def test_stage_labels_restore_single_stage_after_project_switch(self):
        from rocket.gui import App

        fields = {'body.length_m': (1000., None, False, False, '', Mock()),
                  'attitude.mode': (1., {}, False, False, '', Mock())}
        form = SimpleNamespace(fields=fields, body_length_label=Mock(), component_tree=Mock(),
                               recovery_limit_group=Mock(), advanced_label=Mock())
        for p, label, tree in (({'boosters': [{}, {}]}, '末级长度 / mm', '末级箭体'),
                               ({}, '整箭总长 / mm', '单级箭体')):
            App._advanced_summary(form, p)
            form.component_tree.item.assert_called_with('stage', text=' '+tree)
            form.body_length_label.configure.assert_called_with(text=label)
            self.assertEqual(fields['body.length_m'][-2], label)
            caption = form.recovery_limit_group.configure.call_args.kwargs['text']
            self.assertEqual('末级主段与上段' in caption, bool(p.get('boosters')))

    def test_hardware_margin_identifies_the_carrier_load_separately(self):
        from rocket.pipeline import run_project
        from rocket.report import summary_text

        p = load_project(Path(__file__).resolve().parents[1] / 'examples' / '山谷三级与分段回收.json')
        p['separation'].update(line_limit_n=6., bay_limit_n=6.)
        result = run_project(p, compare_models=False)
        summary = result['flight']['summary']
        self.assertLess(summary['carrier_opening_load_n'], 6.)
        self.assertGreater(summary['max_opening_load_n'], 6.)
        text = summary_text(result)
        self.assertIn(f"各级最大开伞载荷估算 {summary['max_opening_load_n']:.4g} N", text)
        self.assertIn(f"余量仅按末级主段与上段计算，最大开伞载荷 {summary['carrier_opening_load_n']:.4g} N", text)
        for key in ('line', 'bay'):
            self.assertAlmostEqual(summary[key+'_margin_n'], 6.-summary['carrier_opening_load_n'])
