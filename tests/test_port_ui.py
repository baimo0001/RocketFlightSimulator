"""The raw record and the main project must stay separate until explicit application."""
import csv
import gc
from pathlib import Path
import tempfile
from time import monotonic
import tkinter as tk
import unittest
import weakref
from unittest.mock import patch

from rocket.gui import App
from rocket.port_ui import _draw_fit, open_port_calibration
from rocket.project import load_project


class PortWindowTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name)/'首飞.csv'
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = App(self.root)
        p = load_project(Path(__file__).resolve().parents[1]/'examples/采样滤波与定高反算.json')
        p['recovery'].update(mode='apogee', static_pressure_cp=0.)
        self.app.load_into_form(p)
        self.app.filepath = Path(self.folder.name)/'current.json'
        self.app.port_calibrate_button.invoke()
        self.dialog = open_port_calibration(self.app)
        self.dialog.window.geometry('740x470')
        self.assertEqual(self.app.analysis_windows, [self.dialog])

    def tearDown(self):
        self.dialog.close()
        self.dialog.executor.shutdown(wait=True, cancel_futures=True)
        self.app.dirty = False
        self.app._close()
        self.app.preview_executor.shutdown(wait=True, cancel_futures=True)
        self.app.render_executor.shutdown(wait=True)
        self.app = self.root = self.dialog = None
        gc.collect()

    def wait(self, timeout=35.):
        end = monotonic()+timeout
        tick = tk.BooleanVar(master=self.root)
        while self.dialog.future is not None and monotonic() < end:
            self.root.after(15, tick.set, True)
            self.root.wait_variable(tick)
        self.assertIsNone(self.dialog.future)

    def test_compact_preview_draws_both_pairs_at_windows_minimum(self):
        canvas = self.dialog.plot
        rows = [dict(time_s=t, pressure_pa=101320-t, fitted_pressure_pa=101319-t,
                     acceleration_m_s2=t, fitted_acceleration_m_s2=t+0.1) for t in (0., 1.)]
        with patch.object(canvas, 'winfo_width', return_value=326), \
                patch.object(canvas, 'winfo_height', return_value=95):
            _draw_fit(canvas, rows)
            traces = [canvas.coords(i) for i in canvas.find_withtag('signal')]
            self.assertEqual(len(traces), 4)
            self.assertTrue(all(0 <= y < 75 for row in traces for y in row[1::2]))
            self.assertLess(max(y for row in traces[:2] for y in row[1::2]),
                            min(y for row in traces[2:] for y in row[1::2]))

    def test_manual_columns_and_events_are_checked_and_cleared_on_reload(self):
        d = self.dialog
        self.assertTrue(d.run_button.instate(['disabled']))
        self.path.write_text('t,p,a\n0,1012,1\n20,1012,2\n40,1011,2\n', encoding='utf-8')
        d.load_path(self.path)
        self.wait()
        for key, value in {'time_column': 't', 'pressure_column': 'p', 'acceleration_column': 'a',
                           'time_unit': 'ms', 'pressure_unit': 'hPa', 'acceleration_unit': 'g',
                           'acceleration_kind': '箭轴比力（含重力响应）', 'command': '1.51',
                           'deployment': '1.62'}.items():
            d.variables[key].set(value)
        from rocket.port_log import read_port_log
        record = read_port_log(self.path, **d._options())
        self.assertEqual(record['time_s'], [0., .02, .04])
        self.assertEqual(record['pressure_pa'][0], 101200.)
        self.assertEqual(record['events'], {'command': 1.51, 'deployment': 1.62})
        events = self.path.with_suffix('.json')
        events.write_text('{"liftoff": 0, "liftoff_detected": 0.02}', encoding='utf-8')
        d.load_events(events)
        self.assertEqual(d._options()['events'], {'liftoff': 0., 'liftoff_detected': .02})
        events.write_text('{"liftoff": 0, "liftoff_detected": -1}', encoding='utf-8')
        with patch('rocket.port_ui.messagebox.showerror') as error:
            d.load_events(events)
            error.assert_called_once()
        self.assertEqual(d._options()['events'], {'liftoff': 0., 'liftoff_detected': .02})
        d.variables['liftoff'].set('nan')
        d.run()
        self.assertIn('起飞', d.status.get())
        self.assertIsNone(d.future)
        d.load_path(self.path)
        self.wait()
        self.assertEqual(d.variables['command'].get(), '')
        self.assertEqual(d.variables['time_unit'].get(), '自动识别')
        d.tabs.select(1)
        self.root.update_idletasks()
        self.assertTrue(d.apply_button.winfo_ismapped())
        self.assertLess(d.apply_button.winfo_rootx()+d.apply_button.winfo_width(),
                        d.window.winfo_rootx()+d.window.winfo_width())
        self.path.write_text('bad\n', encoding='utf-8')
        enabled = gc.isenabled()
        gc.disable()
        try:
            d.load_path(self.path)
            failed = weakref.ref(d.future)
            self.wait()
            # Drain the worker so only a cycle could still hold the Future.
            d.executor.submit(lambda: None).result(timeout=5)
            self.assertIsNone(failed())
        finally:
            if enabled:
                gc.enable()
            gc.collect()
        self.assertTrue(d.run_button.instate(['disabled']))

    def test_raw_acceleration_correction_is_opt_in_and_resets_on_another_file(self):
        d = self.dialog
        self.path.write_text('time_s,pressure_pa,axial_specific_force_g\n0,101200,1.11\n.01,101199,1.11\n.02,101198,1.11\n')
        d.load_path(self.path)
        self.wait()
        self.assertNotIn('accel_calibration',d._options())
        self.app.variables['recovery.accel_errors_enabled'].set(True)
        self.app.variables['recovery.accel_cal_scale_pct'].set('3')
        self.app.variables['recovery.accel_cal_offset_mg'].set('80')
        d.correction_button.invoke()
        self.assertEqual(d._options()['accel_calibration'],dict(scale_pct=3.,offset_mg=80.))
        d.load_path(self.path)
        self.wait()
        self.assertNotIn('accel_calibration',d._options())

    def test_no_trigger_can_still_apply_fit_and_source_changes_block_reuse(self):
        d = self.dialog
        self.path.write_text('time_s,pressure_pa,axial_specific_force_m_s2\n'
                             '0,101224,9.8\n0.02,101222,12\n0.04,101220,15\n', encoding='utf-8')
        d.load_path(self.path)
        self.wait()
        self.path.write_text(self.path.read_text().replace('101224', '101225'), encoding='utf-8')
        d.run()
        self.wait()
        self.assertIn('重新导入', d.status.get())
        self.assertIsNone(d.result)
        d.load_path(self.path)
        self.wait()
        with patch('rocket.port_fit.calibrate_port', return_value={'trigger': None}), \
                patch('rocket.port_fit.fit_summary', return_value='目标不可达'):
            d.run()
            self.wait()
            self.assertTrue(d.apply_button.instate(['disabled']))
            self.assertTrue(d.fit_only_button.instate(['!disabled']))
            d.variables['command'].set('3.5')
            self.assertIsNone(d.result)
            self.assertTrue(d.fit_only_button.instate(['disabled']))
            d.run()
            self.wait()
        p = self.app.get_project()
        p['recovery']['static_pressure_cp'] = .07
        with patch('rocket.port_fit.apply_port_fit', return_value=p) as execute:
            d.fit_only_button.invoke()
            self.assertFalse(execute.call_args.kwargs['include_trigger'])
        self.assertTrue(d.closed)
        self.assertEqual(self.app.get_project()['recovery']['mode'], 'apogee')
        self.assertEqual(self.app.get_project()['recovery']['static_pressure_cp'], .07)

    def test_sensor_export_calibrates_without_reading_truth_or_mutating_source(self):
        from rocket.kernel import integrate_flight
        from rocket.motor import build_motor
        d = self.dialog
        p = self.app.get_project()
        p['recovery'].update(static_pressure_cp=.064)
        f = integrate_flight(p, build_motor(p), dict(record_sensor=True, skip_risk=True), retain_samples=False)
        with self.path.open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.DictWriter(stream, ['time_s','port_pressure_pa','axial_specific_force_m_s2'],
                                    extrasaction='ignore')
            writer.writeheader()
            writer.writerows(f['sensor_samples'])
        original = self.app.get_project()
        source_path = self.app.filepath
        d.load_path(self.path)
        self.wait()
        d.variables['ignition'].set('0')
        heartbeat = []
        self.root.after(1, lambda: heartbeat.append(True))
        d.run()
        self.wait(timeout=120)
        self.assertTrue(heartbeat)
        self.assertIsNotNone(d.result, d.status.get())
        self.assertAlmostEqual(d.result['static_pressure_cp'], .064, delta=.01)
        self.assertIsNotNone(d.result['trigger'], d.result.get('trigger_error'))
        d.preview.select(1)
        self.root.update()
        self.assertEqual(len(d.plot.find_withtag('signal')), 4, d.plot.winfo_geometry())
        self.assertEqual(original, self.app.get_project())
        self.assertFalse(self.app.dirty)
        with patch('rocket.port_ui.filedialog.askdirectory',return_value=self.folder.name):
            d.export_button.invoke()
            self.wait()
        self.assertIn('已导出', d.status.get())
        self.app.variables['separation.target_m'].set('45')
        with patch('rocket.port_ui.messagebox.showerror') as error:
            d.apply_button.invoke()
            error.assert_called_once()
        self.assertFalse(d.closed)
        self.app.variables['separation.target_m'].set('50')
        d.apply_button.invoke()
        self.assertTrue(d.closed)
        self.assertTrue(self.app.dirty)
        self.assertEqual(source_path, self.app.filepath)
        current = self.app.get_project()
        self.assertEqual(current['montecarlo'], original['montecarlo'])
        self.assertEqual(current['recovery']['mode'], 'ascent_altitude')
        self.assertAlmostEqual(current['recovery']['time_gain_m_s'], d.result['trigger']['time_gain_m_s'], places=6)
