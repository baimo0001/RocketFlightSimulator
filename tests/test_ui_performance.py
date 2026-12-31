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

    def test_schematic_tracks_geometry_and_mass_but_ignores_nondrawing_edits(self):
        from copy import deepcopy

        app = self.app
        self.wait_for(lambda: app.schematic.winfo_width() > 150 and app.schematic.winfo_height() > 110)
        app.result = run_project(app.get_project(), compare_models=False)
        app.stale = False
        app.draw_schematic()
        original = app.schematic.find_all()
        self.assertTrue(original)
        app.result = deepcopy(app.result)
        body = app.result['project']['body']
        body['drag_coefficient'] += .03
        app.draw_schematic()
        self.assertEqual(original, app.schematic.find_all())
        # Both the visible silhouette and calculated markers can change independently.
        for key, value in [('nose_shape', 'ellipsoid'), ('fin_sweep_m', body['fin_sweep_m'] + .01),
                           ('transition_length_m', .03), ('aft_diameter_m', body['diameter_m'] * .8)]:
            previous = app.schematic.find_all()
            body[key] = value
            app.draw_schematic()
            self.assertNotEqual(previous, app.schematic.find_all(), key)
        previous = app.schematic.find_all()
        app.result['analysis']['cg_initial_m'] += .02
        app.draw_schematic()
        self.assertNotEqual(previous, app.schematic.find_all())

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

    def test_hidden_charts_wait_for_comparison_and_a_quiet_editor(self):
        from concurrent.futures import Future
        from threading import Event

        app = self.app
        app.show_page('结果')
        app.apply_result(run_project(app.get_project(), compare_models=False))
        app.compare_stop = Event()
        app.compare_future = Future()
        self.wait_for(lambda: app.canvases and app.canvases[0].presented)
        self.assertIsNone(app.motor_preload_job)
        flight = app.canvases[0]
        app._preload_motor(flight)
        self.assertNotIn('motor', app.plots_built)
        app.compare_future.set_result({})
        app._poll_comparison()
        self.assertIsNotNone(app.motor_preload_job)
        app.invalidate()
        self.wait_for(lambda: app.motor_preload_job is None)
        self.assertNotIn('motor', app.plots_built)
        self.assertFalse(app.prepared_plots)

    def test_idle_flight_reuses_both_figures_and_clears_the_previous_zoom(self):
        from rocket.plot_view import PlotRenderer, PlotView

        app = self.app
        app.show_page('结果')
        app.apply_result(run_project(app.get_project(), compare_models=False))
        self.wait_for(lambda: app.canvases and app.canvases[0].presented)
        canvas = app.canvases[0]
        left = canvas.figure.axes[0]
        line = canvas.plot_renderer.canvas.figure.axes[0].lines[0]
        canvas.toolbar.push_current()
        left.set_xlim(1., 3.)
        canvas.toolbar.push_current()
        canvas.draw()
        self.wait_for(lambda: canvas.presented.limits[0]['xlim'] == (1., 3.))
        photo = canvas._tkphoto
        project = app.get_project()
        project['body']['drag_coefficient'] = .83
        project['solver']['output_step_s'] = .005
        changed = run_project(project, compare_models=False)
        app.apply_result(changed)
        self.assertIs(app.canvases[0], canvas)
        self.assertIsNone(canvas.presented)
        self.assertIsNotNone(canvas.render_future)
        self.assertEqual(str(canvas.toolbar._buttons['Save'].cget('state')), 'disabled')
        self.wait_for(lambda: canvas.presented)
        self.assertIs(canvas.figure.axes[0], left)
        self.assertIs(canvas.plot_renderer.canvas.figure.axes[0].lines[0], line)
        self.assertEqual(str(canvas.toolbar._buttons['Back'].cget('state')), 'disabled')
        self.assertEqual(str(canvas.toolbar._buttons['Save'].cget('state')), 'normal')
        self.assertEqual(list(line.get_ydata()), [r['altitude_m'] for r in changed['flight']['samples']])
        current = canvas.presented
        image, _, expected = PlotRenderer(changed, 'flight_combined').render(
            PlotView(current.width, current.height, current.dpi, ()))
        self.assertTrue(canvas.plot_renderer.canvas.buffer_rgba().tobytes() == image.tobytes())
        if image.size == (photo.width(), photo.height()):
            self.assertIs(canvas._tkphoto, photo)
        from PIL import ImageTk
        self.assertTrue(ImageTk.getimage(canvas._tkphoto).tobytes() == image.tobytes())
        # Tk owns navigation. The Agg worker receives explicit view limits.
        for updated, fresh in zip(canvas.figure.axes, expected.axes, strict=True):
            self.assertEqual(updated._get_view(), fresh._get_view())
        for figure in (canvas.figure, canvas.plot_renderer.canvas.figure):
            for updated, fresh in zip(figure.axes, expected.axes, strict=True):
                self.assertEqual(updated.get_xlim(), fresh.get_xlim())
                self.assertEqual(updated.get_ylim(), fresh.get_ylim())
                for actual, reference in zip(updated.lines, fresh.lines, strict=True):
                    self.assertEqual(list(actual.get_xdata()), list(reference.get_xdata()))
                    self.assertEqual(list(actual.get_ydata()), list(reference.get_ydata()))

    def test_late_frame_keeps_the_next_flight_preview_visible(self):
        app = self.app
        app.show_page('结果')
        result = run_project(app.get_project(), compare_models=False)
        app.apply_result(result)
        self.wait_for(lambda: app.canvases and app.canvases[0].presented)
        app.busy = True
        try:
            app._show_curve_preview([(0., 0.), (1., 2.), (3., 0.)])
            preview = app.curve_preview
            before = preview.find_all()
            self.assertTrue(before)
            w, h = preview.winfo_width(), preview.winfo_height()
            preview.event_generate('<Configure>', width=w, height=h)
            self.assertEqual(preview.find_all(), before)
            preview.event_generate('<Configure>', width=w+50, height=h)
            self.assertNotEqual(preview.find_all(), before)
            app._queue_motor_preload(app.canvases[0])
            self.assertIsNotNone(app.curve_preview)
            self.assertTrue(app.curve_preview.winfo_ismapped())
        finally:
            app.busy = False
        app.apply_result(result)
        self.wait_for(lambda: app.curve_preview is None)

    def test_marker_count_and_inflight_updates_require_a_fresh_chart(self):
        app = self.app
        app.show_page('结果')
        result = run_project(app.get_project(), compare_models=False)
        app.apply_result(result)
        self.wait_for(lambda: app.canvases and app.canvases[0].presented)
        previous = app.canvases[0]
        previous.toolbar.pan()
        self.assertFalse(previous.refresh_flight(result))
        previous.toolbar.pan()
        previous.toolbar.zoom()
        self.assertFalse(previous.refresh_flight(result))
        previous.toolbar.zoom()
        with patch.object(previous, 'save_future', object()):
            self.assertFalse(previous.refresh_flight(result))
        with patch.object(previous, 'render_future', object()):
            self.assertFalse(previous.refresh_flight(result))
        flight = result['flight']
        dense = dict(flight, samples=[flight['samples'][0]] * 25_001)
        self.assertFalse(previous.refresh_flight(dict(result, flight=dense)))
        events = [e for e in flight['events'] if e['event'] != 'deployment']
        app.apply_result(dict(result, flight=dict(flight, events=events)))
        self.assertTrue(previous.closed)
        self.wait_for(lambda: app.canvases and app.canvases[0].presented)
        self.assertIsNot(app.canvases[0], previous)
        self.assertEqual(len(app.canvases[0].figure.axes[0].lines), 7)

    def test_flight_pane_preserves_curves_labels_and_frame_ownership_on_resize(self):
        from rocket.plot_view import PlotRenderer, PlotView

        result = run_project(self.app.get_project(), compare_models=False)
        chart = PlotRenderer(result, 'flight_combined')
        frames = []
        for w, h, dpi in [(698, 98, 100), (732, 155, 100), (1020, 232, 100),
                          (950, 440, 100), (1120, 168, 140)]:
            view = PlotView(w, h, dpi, ())
            image, _, _ = chart.render(view)
            figure = chart.canvas.figure
            self.assertFalse(figure.get_constrained_layout())
            renderer = chart.canvas.get_renderer()
            for axis, field in zip(figure.axes, ('altitude_m', 'velocity_m_s'), strict=True):
                self.assertEqual(list(axis.lines[0].get_ydata()),
                                 [r[field] for r in result['flight']['samples']])
                for box in (axis.get_tightbbox(renderer), axis.yaxis.label.get_window_extent(renderer)):
                    self.assertGreaterEqual(min(box.x0, box.y0), -1.)
                    self.assertLessEqual(max(box.x1 - w, box.y1 - h), 1.)
            legend = figure.axes[0].get_legend().get_window_extent(renderer)
            if h/dpi < 1.35:
                right = figure.axes[1].yaxis.label.get_window_extent(renderer)
                self.assertLess(right.x1, legend.x0)
            frames.append((image, image.tobytes()))
        # A later render reuses the Agg buffer. Previously returned pixels must not move.
        edited = self.app.get_project()
        edited['body']['drag_coefficient'] += .12
        result = run_project(edited, compare_models=False)
        chart.result = result
        changed, _, updated = chart.render(view)
        expected, _, fresh = PlotRenderer(result, 'flight_combined').render(view)
        self.assertTrue(changed.tobytes() != frames[-1][1])
        self.assertTrue(changed.tobytes() == expected.tobytes())
        for a, b in zip(updated.axes, fresh.axes, strict=True):
            self.assertEqual(a._get_view(), b._get_view())
        for image, original in frames:
            self.assertTrue(image.tobytes() == original)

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
