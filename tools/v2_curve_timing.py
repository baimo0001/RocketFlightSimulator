"""Measure the coarse chart, full chart, and completion of model diagnostics separately."""
import argparse
from contextlib import nullcontext
import hashlib
import json
import platform
import sys
import time
import tkinter as tk
from pathlib import Path

import numpy as np
from rocket.gui import App
from rocket.project import load_project


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--count',type=int,default=20)
    parser.add_argument('--timeout-s',type=int,default=100,help='Watchdog for the full series, not a latency criterion')
    parser.add_argument('--profile', action='store_true')
    measure(parser.parse_args())


def _translated():
    if sys.platform != 'darwin' or platform.machine() != 'x86_64':
        return False
    # Rosetta also reports x86_64. A translated timing is diagnostic only.
    import subprocess
    value = subprocess.check_output(['/usr/sbin/sysctl', '-in', 'sysctl.proc_translated'])
    return value.strip() == b'1'


def measure(args):
    # Match app.py for both the source and the frozen benchmark.
    if sys.platform == 'win32':
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
    root=tk.Tk()
    root.attributes('-alpha',0.)
    p=load_project(args.project)
    p['attitude']['mode']='B'
    p['wind']['speed_m_s']=3.
    app=App(root,p)
    rows=[]
    gaps=[]
    start=None
    last=None
    old_preview=app._show_curve_preview
    old_primary=app.apply_result
    old_ready=app._queue_motor_preload
    old_compare=app._poll_comparison

    def tick():
        nonlocal last
        t=time.monotonic()
        if last is not None:
            gaps.append(t-last)
        last=t
        root.after(10,tick)

    def run():
        nonlocal start
        rows.append({})
        start=time.monotonic()
        app.variables['body.drag_coefficient'].set(str(.49+.001*(len(rows)-1)))
        app.run()

    def preview(points):
        old_preview(points)
        assert app.curve_preview.winfo_ismapped() and '粗步长' in app.results_banner.get()
        rows[-1]['preview']=time.monotonic()-start

    def primary(payload):
        old_primary(payload)
        rows[-1]['primary']=time.monotonic()-start

    def ready(reference):
        old_ready(reference)
        if start is not None and 'primary' in rows[-1] and 'chart' not in rows[-1]:
            assert app.curve_preview is None
            root.update_idletasks()
            rows[-1]['chart']=time.monotonic()-start
            completed()

    def compare():
        waiting=app.compare_stop is not None
        old_compare()
        if not waiting or app.compare_stop is not None:
            return
        rows[-1]['comparison']=time.monotonic()-start
        assert app.result['flight']['assessment']['model_sensitivity'] in ('low','high')
        completed()

    def completed():
        # Tk may finish drawing the first chart after model comparison.
        # Require both callbacks in either order and retain their actual times.
        row=rows[-1]
        if 'chart' not in row or 'comparison' not in row or 'including_comparison' in row:
            return
        row['including_comparison']=max(row['chart'],row['comparison'])
        if len(rows)<=args.count:
            root.after(200,run)
            return
        warm=rows[1:]
        p95={k:float(np.percentile([r[k] for r in warm],95)) if all(k in r for r in warm) else None
             for k in ('preview','primary','chart','including_comparison')}
        report=dict(platform=platform.platform(),python=platform.python_version(),unit='seconds',
                    system=platform.system(),architecture=platform.machine(),packaged=bool(getattr(sys,'frozen',False)),
                    translated=_translated(),
                    input_sha256=hashlib.sha256(args.project.read_bytes()).hexdigest(),post_hoc=True,
                    trigger='edit and immediately run',first_trigger_ms=500,warmup='after map',window='Tk mapped, alpha=0',cold=rows[0],
                    warm=warm,p95=p95,missing_preview=sum('preview' not in r for r in warm),
                    stalls=sum(t>.2 for t in gaps),max_gap_s=max(gaps))
        if args.profile:
            from tools.research.preview31 import profile
            report['profile'] = profile(warm)
            print(report['profile'], flush=True)
        args.output.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
        if sys.stdout:
            print(p95,report['missing_preview'],report['stalls'],report['max_gap_s'],flush=True)
        app.dirty=False
        root.after(20,app._close)

    app._show_curve_preview=preview
    app.apply_result=primary
    app._queue_motor_preload=ready
    app._poll_comparison=compare
    app.schedule_warmup()
    root.after(50,tick)
    root.after(500,run)
    root.after(args.timeout_s*1000,root.destroy)
    context = nullcontext()
    if args.profile:
        from tools.research.preview31 import instrument
        context = instrument(lambda: rows[-1])
    with context:
        root.mainloop()
    if len(rows)!=args.count+1 or 'including_comparison' not in rows[-1]:
        raise RuntimeError('Incomplete rendering measurement')


if __name__=='__main__':
    main()
