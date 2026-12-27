"""Project snapshots and common-random-number comparisons, with Tk kept on the main thread."""
from concurrent.futures import ThreadPoolExecutor
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from .project import load_project, ProjectError, validate_project
from .scenarios import compare, export_comparison, snapshot


def open_scenarios(app):
    return ScenarioWindow(app)


class ScenarioWindow:
    def __init__(self, app):
        self.app = app
        self.window = top = tk.Toplevel(app.root)
        top.title('方案对比 · 配对散布')
        top.transient(app.root)
        top.protocol('WM_DELETE_WINDOW', self.close)
        self.result = self.future = None
        self.closed = False
        self.cancel = threading.Event()
        panel = ttk.Frame(top, padding=18)
        panel.pack(fill='both', expand=True)
        ttk.Label(panel, text='当前工程为基准，每个方案使用同一批风场抽样、导轨扰动与随机种子。').pack(anchor='w')
        ttk.Label(panel, text='保存快照并关闭此窗口后，可返回主窗口修改设计。方案随工程保存，最多 8 个。').pack(anchor='w', pady=(2, 12))
        self.table = ttk.Treeview(panel, columns=('count','valid','height','se','p95'), height=8)
        for key, label, width in (('#0','对照方案',175), ('count','着地配对',84), ('valid','均有效',78),
                                  ('height','最高点差 / m',112), ('se','标准误 / m',98), ('p95','落点间距 P95 / m',140)):
            self.table.heading(key, text=label)
            self.table.column(key, width=width, minwidth=64, anchor='w' if key=='#0' else 'e')
        self.table.pack(fill='both', expand=True)
        edit = ttk.Frame(panel)
        edit.pack(fill='x', pady=(10, 14))
        self.controls = []
        for label, fn in [('保存当前快照', self.add), ('导入工程', self.add_file),
                          ('与当前方案互换', self.swap), ('移除所选', self.remove)]:
            button = ttk.Button(edit, text=label, command=lambda f=fn: self.guard(f))
            button.pack(side='left', padx=(0, 6))
            self.controls.append(button)
        ttk.Label(panel, text='最高点差取对照减当前。落点间距取主段水平距离。仅计两边均着地的配对，含模型范围外样本。').pack(anchor='w')
        run = ttk.Frame(panel)
        run.pack(fill='x', pady=(12, 0))
        self.count = tk.StringVar(top, '32')
        self.seed = tk.StringVar(top, str(app.project.get('montecarlo', {}).get('seed', 12345)))
        for label, value in [('每方案次数',self.count), ('种子',self.seed)]:
            ttk.Label(run, text=label).pack(side='left', padx=(0, 4))
            entry = ttk.Entry(run, textvariable=value, width=9)
            entry.pack(side='left', padx=(0, 8))
            self.controls.append(entry)
        button = ttk.Button(run, text='运行配对', command=lambda: self.guard(self.start))
        button.pack(side='left')
        self.controls.append(button)
        self.stop = ttk.Button(run, text='停止', command=self.cancel.set, state='disabled')
        self.stop.pack(side='left', padx=5)
        self.save = ttk.Button(run, text='导出 CSV 与 JSON', command=lambda: self.guard(self.export), state='disabled')
        self.save.pack(side='right')
        self.status = tk.StringVar(top)
        ttk.Label(panel, textvariable=self.status).pack(anchor='w', pady=(12, 0))
        self.refresh()
        top.grab_set()

    def guard(self, fn):
        try:
            fn()
        except (ValueError, ProjectError, OSError) as exc:
            messagebox.showerror('方案对比', str(exc), parent=self.window)

    def refresh(self):
        self.table.delete(*self.table.get_children())
        for i, variant in enumerate(self.app.project.get('variants', [])):
            self.table.insert('', 'end', iid=str(i), text=variant['name'])
        self.status.set('请选中一个快照进行互换或移除。比较时以当前工程的散布设置为准。')
        self.result = None
        self.save.state(['disabled'])

    def apply(self, project, variants, swap=False):
        if variants:
            project['variants'] = variants
        else:
            project.pop('variants', None)
        validate_project(project)
        if swap:
            self.app.load_into_form(project)
        else:
            self.app.project = project
        self.app.invalidate()
        self.refresh()

    def add(self, other=None):
        p = self.app.get_project()
        variants = p.get('variants', [])
        name = simpledialog.askstring('保存对照', '方案名称', parent=self.window,
                                      initialvalue=other['name'] if other else f'方案 {len(variants)+1}')
        if name is not None:
            self.apply(p, [*variants, dict(name=name.strip(), project=snapshot(other or p))])

    def add_file(self):
        path = filedialog.askopenfilename(parent=self.window, filetypes=[('JSON 工程', '*.json')])
        if path:
            self.add(load_project(path))

    def selected(self):
        selected = self.table.selection()
        if len(selected) != 1:
            raise ProjectError('请先选中一个方案。')
        return int(selected[0])

    def swap(self):
        i = self.selected()
        p = self.app.get_project()
        variants = p['variants']
        other = snapshot(variants[i]['project'])
        name = simpledialog.askstring('互换基准', '原当前方案另存为', parent=self.window,
                                      initialvalue=p.get('name') or '原设计')
        if name is not None:
            variants[i] = dict(name=name.strip(), project=snapshot(p))
            self.apply(other, variants, swap=True)

    def remove(self):
        i = self.selected()
        p = self.app.get_project()
        if messagebox.askyesno('移除快照', '移除所选快照？原工程文件保持不变。', parent=self.window):
            p['variants'].pop(i)
            self.apply(p, p['variants'])

    def start(self):
        p = self.app.get_project()
        config = dict(trials=int(self.count.get()), seed=int(self.seed.get()))
        self.refresh()
        self.cancel.clear()
        self.progress = (0, config['trials']*(len(p.get('variants', []))+1))
        self.pool = ThreadPoolExecutor(max_workers=1)
        for widget in self.controls:
            widget.state(['disabled'])
        self.stop.state(['!disabled'])
        self.future = self.pool.submit(compare, p, config, self.cancel, self.update_progress)
        self.poll()

    def update_progress(self, n, total):
        self.progress = n, total

    def poll(self):
        if self.closed:
            return
        if not self.future.done():
            self.status.set('正在计算  %d / %d' % self.progress)
            self.window.after(100, self.poll)
            return
        self.pool.shutdown(wait=False)
        for widget in self.controls:
            widget.state(['!disabled'])
        self.stop.state(['disabled'])
        try:
            result = self.future.result()
        except Exception as exc:
            self.status.set('计算中止')
            messagebox.showerror('方案对比', str(exc), parent=self.window)
            return
        if result['cancelled']:
            self.status.set('已停止，本轮结果未保留。')
            return
        self.result = result
        for i, row in enumerate(result['summary']):
            values = [str(row['paired'])+'/'+str(result['config']['trials']), row['valid_pairs']]
            values.extend('—' if row[k] is None else f'{row[k]:.4f}'
                          for k in ('mean_delta_height_m','standard_error_m','p95_landing_distance_m'))
            self.table.item(str(i), values=values)
        self.status.set('比较完成。未着地与失败工况详见导出的逐次记录。')
        self.save.state(['!disabled'])

    def export(self):
        folder = filedialog.askdirectory(parent=self.window, title='保存配对比较结果')
        if folder:
            from pathlib import Path
            if any((Path(folder)/f).exists() for f in ('paired.json', 'paired.csv')):
                if not messagebox.askyesno('替换结果', '此目录已有比较结果，确定覆盖这两个导出文件？',
                                           parent=self.window):
                    return
            export_comparison(self.result, folder)
            self.status.set('已导出 paired.csv 和 paired.json')

    def close(self):
        self.closed = True
        self.cancel.set()
        if self.future is not None:
            self.pool.shutdown(wait=False)
        self.window.destroy()
