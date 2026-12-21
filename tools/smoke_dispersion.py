"""Exercise the real dispersion window and spawn workers in a frozen app."""
import json
from pathlib import Path
from time import monotonic


def start_gui_smoke(app, directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    deadline = monotonic() + 100
    panel = app.open_dispersion()
    from rocket.dispersion import validate_config
    final_config = validate_config(dict(trials=6, seed=321, workers=2, latitude_deg=30., longitude_deg=120.))
    panel._set_config(dict(final_config, trials=500, seed=320))
    errors = []
    kinds = ('dispersion_scatter', 'dispersion_deployment', 'dispersion_sensitivity')
    frames = []
    export = None
    cancelled_rows = None

    def failed(message):
        errors.append(str(message))
        (directory / 'error.txt').write_text(str(message), encoding='utf-8')
        app.dirty = False
        app._close()

    app.root.report_callback_exception = lambda kind, value, tb: failed(value)
    panel.run()

    def poll():
        nonlocal export, cancelled_rows
        if errors or app.closed:
            return
        if monotonic() > deadline:
            failed('Dispersion GUI did not finish its complete run/plots/export')
            return
        if cancelled_rows is None:
            if panel.cancel_event is not None:
                if float(panel.progress['value']) >= 1 and not panel.cancel_event.is_set():
                    panel.cancel_button.invoke()
            else:
                first = panel.result
                if not (first and first['cancelled'] and first['config']['seed'] == 320
                        and 0 < first['completed'] == len(first['trials']) < 500
                        and '已取消' in panel.summary_text.get('1.0', 'end')):
                    failed('Cancellation did not preserve the completed trials')
                    return
                cancelled_rows = first['completed']
                panel._set_config(final_config)
                panel.run_button.invoke()
                if panel.cancel_event is None:
                    failed('Could not restart in the same window')
                    return
        elif panel.cancel_event is not None:
            # The previous snapshot stays visible until the next run completes.
            pass
        elif panel.result is None or panel.result['config']['seed'] != 321 or panel.result['cancelled']:
            failed(panel.status.get())
            return
        elif len(frames) < len(kinds):
            kind = kinds[len(frames)]
            panel.result_tabs.select(panel.plot_frames[kind])
            canvas = panel.plots.get(kind)
            if canvas is not None and canvas.presented is not None:
                widget = canvas.get_tk_widget()
                frame = canvas.presented
                if (widget.winfo_ismapped() and frame.width == widget.winfo_width()
                        and frame.height == widget.winfo_height()):
                    frames.append(kind)
        elif export is None:
            from rocket.dispersion_report import export_dispersion
            panel.result_tabs.select(panel.plot_frames['dispersion_scatter'])
            export = app.render_executor.submit(export_dispersion, panel.result, directory / 'report')
        elif export.done():
            try:
                export.result()
                result = panel.result
                assert result['completed'] == 6 and sum(r['status']=='landed' for r in result['trials']) == 6
                assert result['summary']['validity']['assessed']==6
                assert '离轨攻角' in panel.summary_text.get('1.0','end')
                snapshot = dict(ok=True, version=result['version'], plots=frames, cancelled_rows=cancelled_rows,
                                completed=result['completed'], seed=result['config']['seed'], workers=result['workers'])
                (directory / 'smoke.json').write_text(json.dumps(snapshot, indent=2), encoding='utf-8')
                if app.root.tk.call('tk', 'windowingsystem') == 'win32':
                    from PIL import ImageGrab
                    window = panel.window
                    x, y = window.winfo_rootx(), window.winfo_rooty()
                    ImageGrab.grab(bbox=(x, y, x+window.winfo_width(), y+window.winfo_height())).save(directory/'window.png')
                app.dirty = False
                app._close()
                return
            except Exception as error:
                failed(error)
                return
        app.root.after(25, poll)

    app.root.after(25, poll)
