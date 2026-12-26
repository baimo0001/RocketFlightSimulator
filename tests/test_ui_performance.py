"""Interaction and resource checks that do not rely on wall-time thresholds."""

import gc
from pathlib import Path
from time import monotonic
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch

from rocket import ui_style as ui
from rocket.gui import App
from rocket.pipeline import run_project
from rocket.project import default_project, load_project


class UiPerformanceTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = App(self.root)
        self.root.geometry('1080x740+20+20')
        self.root.deiconify()

    def tearDown(self):
        self.app.dirty = False
        self.app._close()
        self.app.preview_executor.shutdown(wait=True, cancel_futures=True)
        self.app.render_executor.shutdown(wait=True)
        self.app = self.root = None
        gc.collect()

    def wait_for(self, condition):
        end = monotonic() + 6
        while monotonic() < end:
            self.root.update()
            if condition():
                return
            self.root.after(8, self.root.quit)
            self.root.mainloop()
        app = self.app
        self.fail(f'Frame not presented: stale={app.stale}, busy={app.busy}, '
                  f'built={app.plots_built}, prepared={list(app.prepared_plots)}, '
                  f'jobs={(app.motor_preload_job, app.plot_preload_job)}')

    def test_highlighting_keeps_the_profile_and_one_double_click_binding(self):
        app = self.app
        self.wait_for(lambda: '起飞质量' in app.overview_text.get()
                      and app.preview_job is app.preview_future is app.schematic_job is None)
        canvas = app.schematic
        original = canvas.find_all()
        callbacks = tuple(canvas._tclCommands)
        binding = canvas.tag_bind('component', '<Double-1>')
        self.assertTrue(binding)
        for key in ['fins', 'tube', 'nose'] * 5:
            app.active_component = key
            app.draw_schematic()
            self.assertEqual(canvas.find_all(), original)
            for part in ('fins', 'tube', 'nose'):
                fill = ui.theme.SELECTED if key == part else ui.theme.SURFACE
                self.assertEqual(canvas.itemcget(part, 'fill'), fill)
        app.show_markers.set(False)
        app.draw_schematic()
        self.assertNotEqual(canvas.find_all(), original)
        self.assertEqual(canvas.tag_bind('component', '<Double-1>'), binding)
        self.assertEqual(tuple(canvas._tclCommands), callbacks)

    def test_appending_form_rows_does_not_regrid_prior_fields(self):
        panel = ttk.Frame(self.root)
        first = ttk.Entry(panel)
        ui.form_row(panel, ttk.Label(panel, text='首行'), first)
        with patch.object(first, 'grid', wraps=first.grid) as grid:
            for n in range(12):
                ui.form_row(panel, ttk.Label(panel, text=n), ttk.Entry(panel))
            grid.assert_not_called()
            with patch.object(panel, 'winfo_width', return_value=340):
                ui._arrange_form(panel)
            grid.assert_called_once()
            self.assertEqual(int(first.grid_info()['column']), 0)
            with patch.object(panel, 'winfo_width', return_value=355):
                ui._arrange_form(panel)
            grid.assert_called_once()
        self.assertEqual(len(panel.grid_slaves()), 26)

    def test_idle_frames_transfer_once_and_are_discarded_on_replacement(self):
        app = self.app
        path = Path(__file__).resolve().parents[1] / 'examples' / '双段分离回收.json'
        app.load_into_form(load_project(path))
        self.root.update()
        result = run_project(app.get_project(), compare_models=False)
        app.show_page('结果')
        app.apply_result(result)
        self.wait_for(lambda: app.canvases and app.canvases[0].presented is not None)
        flight = app.canvases[0]
        # A pending resize that ends without another frame must not lose the
        # queued work. Exercise this transition without relying on OS timing.
        app._discard_prepared_plots()
        with patch.object(flight, 'resize_job', 'pending'):
            app._preload_next_plot(flight)
            self.assertIsNotNone(app.plot_preload_job)
        self.wait_for(lambda: 'stability' in app.prepared_plots
                      and app.prepared_plots['stability'].future.done())
        frame = app.prepared_plots['separation']
        self.assertNotIn('separation', app.plots_built)
        self.assertIsNone(frame.future.exception())
        app.plot_tabs.select(app.plot_frames['separation'])
        self.wait_for(lambda: any(c.plot_renderer is frame.renderer and c.presented
                                  for c in app.canvases))
        graph = next(c for c in app.canvases if c.plot_renderer is frame.renderer)
        self.assertNotIn('separation', app.prepared_plots)
        self.assertIs(graph.figure, frame.future.result()[2])
        self.assertEqual(len(graph.figure.axes), 2)
        self.assertEqual(graph.presented.width, graph.get_tk_widget().winfo_width())
        self.assertIsNotNone(app.prepared_plots.get('stability'))
        app.apply_result(run_project(default_project(), compare_models=False))
        self.assertTrue(graph.closed)
        self.assertEqual(app.prepared_plots, {})
        self.assertIsNone(app.plot_preload_job)

    def test_popout_keeps_its_own_zoom_and_shares_only_toolbar_icons(self):
        app = self.app
        app.show_page('结果')
        app.apply_result(run_project(app.get_project(), compare_models=False))
        self.wait_for(lambda: app.canvases and app.canvases[0].presented)
        source = app.canvases[0]
        app.popout_plot()
        window = next(w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel))
        popup = next(w.canvas for w in window.winfo_children() if hasattr(w, 'canvas'))
        self.wait_for(lambda: popup.presented and popup.presented == popup._view())
        self.assertIsNot(source.figure, popup.figure)
        self.assertIs(source.toolbar._buttons['Home']._ntimage, popup.toolbar._buttons['Home']._ntimage)
        original = source.figure.axes[0].get_xlim()
        popup.figure.axes[0].set_xlim(1., 3.)
        popup.draw()
        self.wait_for(lambda: popup.presented.limits[0]['xlim'] == (1., 3.))
        self.assertEqual(source.figure.axes[0].get_xlim(), original)
        window.destroy()
        self.assertTrue(popup.closed)
        self.assertTrue(source.toolbar._buttons['Home'].cget('image'))

    def test_short_charts_keep_data_and_restore_stacked_axes_when_enlarged(self):
        from rocket.plot_view import PlotRenderer, PlotView

        result = run_project(self.app.get_project(), compare_models=False)
        for kind in ('motor', 'stability', 'aerodynamics'):
            renderer = PlotRenderer(result, kind)
            renderer.render(PlotView(729, 130, 100., ()))
            axes = renderer.canvas.figure.axes
            data = [tuple(line.get_ydata()) for ax in axes for line in ax.lines]
            self.assertTrue(all(ax.get_position().height > .3 for ax in axes))
            self.assertLess(axes[0].get_position().x1, axes[1].get_position().x0)
            self.assertEqual(axes[0].get_title(), axes[0].get_ylabel())
            limits = tuple(ax._get_view() for ax in axes)
            renderer.render(PlotView(1080, 610, 100., limits))
            self.assertGreater(axes[0].get_position().y0, axes[-1].get_position().y1)
            self.assertTrue(axes[0].yaxis.label.get_visible())
            self.assertEqual(axes[0].get_title(), '')
            self.assertEqual(data, [tuple(line.get_ydata()) for ax in axes for line in ax.lines])
