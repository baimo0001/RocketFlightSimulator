"""Import, review and explicitly apply an apogee flight calibration."""
import json
import math
from pathlib import Path
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import ui_style as ui
from .measurements import inspect_csv
from .project import ProjectError, validate_project
from .separation_ui import _configuration, _RecoveryWindow


_AUTO = '自动识别'
_SIGNALS = (
    ('time', '时间', 'time_s', ('s', 'ms')),
    ('pressure', '静压', 'port_pressure_pa', ('Pa', 'hPa', 'kPa')),
    ('acceleration', '加速度', 'axial_specific_force_m_s2', ('m/s²', 'g')),
)
_KINDS = {_AUTO: 'auto', '箭轴比力（含重力响应）': 'axial', '垂向加速度（已去重力）': 'vertical'}
_EVENTS = {
    'ignition': '点火',
    'liftoff': '实际起飞',
    'liftoff_detected': '检测到起飞',
    'apogee': '最高点',
    'pressure_reference': '压力参考信号',
    'pressure_output': '对应的压力输出',
    'command': '开伞指令',
    'deployment': '机构动作 / 开始充伞',
    'inflated': '充伞完成',
}


def open_port_calibration(app):
    for window in app.analysis_windows:
        if isinstance(window, PortCalibrationWindow) and not window.closed:
            window.window.lift()
            return window
    window = PortCalibrationWindow(app, app.get_project())
    app.analysis_windows.append(window)
    return window


def _fit(project, path, options, source_hash, cancel, progress):
    """Worker entry point. No Tk objects or mutable editor state on this thread."""
    from .port_log import read_port_log

    record = read_port_log(path, **options)
    if record['source_sha256'] != source_hash:
        raise ProjectError('文件已发生变化，请重新导入并核对表头。')
    from .port_fit import calibrate_port
    return calibrate_port(project, record, cancel=cancel, progress=progress)


def _inspect(path):
    data = inspect_csv(path)
    data['count'] = len(data.pop('rows'))
    return data


def _note(parent, text):
    label = ttk.Label(parent, text=text, style='Subtitle.TLabel', wraplength=320)
    label.pack(fill='x', pady=(0, 8))
    label.bind('<Configure>', lambda e: label.configure(wraplength=max(1, e.width)))


def _draw_fit(canvas, rows):
    """Only thin the displayed trace. All residuals remain available on export."""
    canvas.delete('all')
    w, h = canvas.winfo_width(), canvas.winfo_height()
    if not rows or w < 200 or h < 72:
        return
    data = rows[:-1:max(1, len(rows)//max(w*2, 1))]+[rows[-1]]
    start, end = data[0]['time_s'], data[-1]['time_s']
    compact = h < 158
    left, right = (84 if compact else 75), w-18
    x = [left+(right-left)*(r['time_s']-start)/(end-start) for r in data]
    for i, (key, label) in enumerate((('pressure_pa', '气压 / Pa'), ('acceleration_m_s2', '加速度 / (m/s²)'))):
        if compact:
            # Keep both signals visible even at the minimum window height
            # with Windows text scaling. Place units beside the trace.
            band = (h-20)/2
            top, bottom = i*band+4, (i+1)*band-4
            unit = 'Pa' if i == 0 else 'm/s²'
            canvas.create_text(left-8, (top+bottom)/2, text=unit, fill=ui.theme.TEXT,
                               font=ui.SMALL_FONT, anchor='e')
        else:
            top, bottom = i*(h-26)/2+29, (i+1)*(h-26)/2-9
            canvas.create_text(left, top-17, text=label, fill=ui.theme.TEXT, font=ui.SMALL_FONT, anchor='w')
        observed = [r[key] for r in data]
        fitted = [r['fitted_'+key] for r in data]
        low, high = min(observed+fitted), max(observed+fitted)
        for v, y in ((high, top), (low, bottom)):
            canvas.create_line(left, y, right, y, fill=ui.theme.LINE)
            if not compact:
                canvas.create_text(left-6, y, text=f'{v:.6g}', font=ui.SMALL_FONT, fill=ui.theme.MUTED, anchor='e')
        for values, color, width in ((observed, ui.theme.MUTED, 1), (fitted, ui.theme.GREEN, 2)):
            points = [(u, bottom-(bottom-top)*(v-low)/max(1.e-9, high-low))
                      for u, v in zip(x, values, strict=True)]
            canvas.create_line(points, fill=color, width=width, tags='signal')
    for t, u, anchor in ((start, left, 'w'), (end, right, 'e')):
        canvas.create_text(u, h-(10 if compact else 14), text=f'{t:.3f} s', anchor=anchor,
                           fill=ui.theme.MUTED, font=ui.SMALL_FONT)


class PortCalibrationWindow(_RecoveryWindow):
    def __init__(self, app, project):
        super().__init__(app)
        self.project = project
        self.path = self.result = self.job = None
        self.fields = {}
        self.variables = {}
        self.scrollers = {}
        self.window.title('首飞气压与加速度标定')
        w = min(1040, app.root.winfo_screenwidth()-48)
        h = min(690, app.root.winfo_screenheight()-96)
        self.window.geometry(f'{w}x{h}')
        self.window.minsize(min(w, 740), min(h, 470))
        pane = ttk.Frame(self.window, padding=14)
        pane.pack(fill='both', expand=True)
        header = ttk.Frame(pane)
        header.pack(fill='x', pady=(0, 10))
        self.browse_button = ttk.Button(header, text='导入首飞 CSV…', command=self.browse)
        self.browse_button.pack(side='left', padx=(0, 12))
        self.file_label = tk.StringVar(pane, '选取最高点开伞的首飞记录，使用同一时间轴上的气压和加速度。')
        filename = ttk.Label(header, textvariable=self.file_label, wraplength=540)
        filename.pack(side='left', fill='x', expand=True)
        filename.bind('<Configure>', lambda e: filename.configure(wraplength=max(1, e.width)))
        self.status = tk.StringVar(pane, '请先在主窗口核对实称质量、发动机推力曲线和首飞环境。')
        status = ttk.Label(pane, textvariable=self.status, wraplength=700)
        status.pack(side='bottom', fill='x', pady=(8, 0))
        status.bind('<Configure>', lambda e: status.configure(wraplength=max(1, e.width)))
        left = ttk.Frame(pane, width=370)
        left.pack(side='left', fill='y', padx=(0, 12))
        left.pack_propagate(False)
        right = ttk.Frame(pane)
        right.pack(fill='both', expand=True)
        self._build_inputs(left)
        self._build_preview(right)
        self._configure_buttons()
        self._show_instructions()
        self.window.bind('<MouseWheel>', self._wheel)
        self.window.bind('<Escape>', lambda e: self.close())

    def _page(self, title):
        page = ttk.Frame(self.tabs)
        self.tabs.add(page, text=title)
        canvas = tk.Canvas(page, highlightthickness=0, background=ui.theme.PANEL, yscrollincrement=16)
        bar = ttk.Scrollbar(page, command=canvas.yview)
        bar.pack(side='right', fill='y')
        canvas.configure(yscrollcommand=bar.set)
        canvas.pack(side='left', fill='both', expand=True)
        content = ttk.Frame(canvas, padding=10)
        item = canvas.create_window(0, 0, anchor='nw', window=content)
        canvas.bind('<Configure>', lambda e: canvas.itemconfigure(item, width=e.width))
        content.bind('<Configure>', lambda e: canvas.configure(scrollregion=canvas.bbox(item)))
        self.scrollers[content] = canvas
        return content

    def _wheel(self, event):
        node = event.widget
        while node is not None and node is not self.window:
            if node in self.scrollers:
                delta = int(event.delta) if sys.platform == 'darwin' else int(event.delta/120)
                self.scrollers[node].yview_scroll(-delta, 'units')
                return 'break'
            node = node.master

    def _reveal(self, widget):
        parent = widget.master.master
        canvas = self.scrollers[parent]
        y = widget.master.winfo_y()+widget.winfo_y()
        pos = canvas.canvasy(0)
        end = y+widget.winfo_height()+8
        if y < pos or end > pos+canvas.winfo_height():
            start = y-8 if y < pos else end-canvas.winfo_height()
            canvas.yview_moveto(max(0, start)/max(1, parent.winfo_height()))

    def _field(self, grid, row, column, key, values=None, width=12):
        variable = tk.StringVar(self.window, _AUTO if values else '')
        if values:
            field = ttk.Combobox(grid, textvariable=variable, state='readonly', values=values, width=width)
        else:
            field = ttk.Entry(grid, textvariable=variable, width=width)
        field.grid(row=row, column=column, sticky='ew', padx=(4, 0), pady=4)
        field.bind('<FocusIn>', lambda e: self._reveal(field))
        self.fields[key], self.variables[key] = field, variable
        variable.trace_add('write', self._invalidate)

    def _build_inputs(self, left):
        actions = ttk.Frame(left)
        actions.pack(side='bottom', fill='x', pady=(10, 0))
        self.run_button = ttk.Button(actions, text='标定并重算门限', style='Primary.TButton', command=self.run)
        self.run_button.pack(side='left', fill='x', expand=True)
        self.cancel_button = ttk.Button(actions, text='取消计算', command=self.cancel.set)
        self.cancel_button.pack(side='right', padx=(8, 0))
        self.tabs = ttk.Notebook(left)
        self.tabs.pack(fill='both', expand=True)
        page = self._page('记录与单位')
        _note(page, '使用测压孔原始压力，勿重复套用软件滑动平均。以加速度计的采样时钟为参考。')
        grid = ttk.Frame(page)
        grid.pack(fill='x', pady=(2, 10))
        grid.columnconfigure(1, weight=1)
        for i, text in enumerate(('信号', 'CSV 列名', '单位')):
            ttk.Label(grid, text=text).grid(row=0, column=i, sticky='w')
        for i, (name, title, _, units) in enumerate(_SIGNALS, 1):
            ttk.Label(grid, text=title).grid(row=i, column=0, sticky='w')
            self._field(grid, i, 1, name+'_column', (_AUTO,), width=10)
            self._field(grid, i, 2, name+'_unit', (_AUTO, *units), width=8)
        kinds = ttk.Frame(page)
        kinds.pack(fill='x', pady=(0, 8))
        kinds.columnconfigure(1, weight=1)
        ttk.Label(kinds, text='加速度类型').grid(row=0, column=0)
        self._field(kinds, 0, 1, 'acceleration_kind', tuple(_KINDS))
        _note(page, '箭轴比力向箭头为正，竖直静止时约为 +1 g。去重力后的垂向加速度向上为正，静止时约为零。'
                    '请勿选择三轴模长。')
        self.correct_raw = tk.BooleanVar(self.window, False)
        self.correction_button = ttk.Checkbutton(page, text='用项目六面标定值校正原始箭轴比力',
                                                variable=self.correct_raw)
        self.correction_button.pack(anchor='w', pady=(0, 4))
        self.correct_raw.trace_add('write', self._invalidate)
        _note(page, '仅用于未校正的单轴原始比力，数据须已按箭头向上为正。已校正或已去重力的记录请保持关闭。')
        _note(page, '可在“事件时刻”补录时间戳。未观测到的机构延迟和充伞时间保留项目值。')
        events = self._page('事件时刻（可选）')
        self.events_button = ttk.Button(events, text='导入事件 JSON…', command=self.browse_events)
        self.events_button.pack(anchor='w', pady=(0, 6))
        _note(events, '以下统一填写秒，时间原点与 CSV 一致。留空时读取 CSV 中的事件标记。'
                      '导入 JSON 会替换下方全部手填值。')
        table = ttk.Frame(events)
        table.pack(fill='x', pady=(0, 8))
        table.columnconfigure(1, weight=1)
        for i, (key, title) in enumerate(_EVENTS.items()):
            ttk.Label(table, text=title+' / s').grid(row=i, column=0, sticky='w')
            self._field(table, i, 1, key)
        _note(events, '压力参考信号和输出应对应同一次独立对时测试。若无记录，请留空。')

    def _build_preview(self, right):
        self.configuration = tk.StringVar(right, _configuration(self.project))
        ttk.Label(right, textvariable=self.configuration, style='PanelTitle.TLabel').pack(anchor='w', pady=(0, 8))
        actions = ttk.Frame(right)
        actions.pack(side='bottom', fill='x', pady=(8, 0))
        self.apply_button = ttk.Button(actions, text='应用标定并切换为上升定高', command=lambda: self.apply(True))
        self.apply_button.pack(fill='x')
        buttons = ttk.Frame(actions)
        buttons.pack(fill='x', pady=(4, 0))
        self.fit_only_button = ttk.Button(buttons, text='仅应用标定', command=lambda: self.apply(False))
        self.fit_only_button.pack(side='left', fill='x', expand=True)
        self.export_button = ttk.Button(buttons, text='导出结果…', command=self.export)
        self.export_button.pack(side='left', fill='x', expand=True, padx=(6, 0))
        ttk.Button(buttons, text='关闭', command=self.close).pack(side='left', padx=(6, 0))
        self.preview = ttk.Notebook(right)
        self.preview.pack(fill='both', expand=True)
        overview, curves = ttk.Frame(self.preview), ttk.Frame(self.preview)
        self.preview.add(overview, text='标定摘要')
        self.preview.add(curves, text='观测与拟合', state='disabled')
        _note(curves, '灰线为观测，绿线为拟合。横轴为首飞记录时间。')
        self.plot = tk.Canvas(curves, width=1, height=1, background=ui.theme.VIEW, highlightthickness=0)
        self.plot.pack(fill='both', expand=True)
        self.plot.bind('<Configure>', lambda e: _draw_fit(self.plot, (self.result or {}).get('samples')))
        self.details = tk.Text(overview, wrap='word', width=20, height=8, state='disabled', font=ui.BODY_FONT,
                               background=ui.theme.INPUT, foreground=ui.theme.TEXT, relief='flat',
                               padx=12, pady=10, spacing3=4)
        bar = ttk.Scrollbar(overview, command=self.details.yview)
        bar.pack(side='right', fill='y')
        self.details.configure(yscrollcommand=bar.set)
        self.details.pack(fill='both', expand=True)

    def _text(self, value):
        self.details.configure(state='normal')
        self.details.delete('1.0', 'end')
        self.details.insert('1.0', value)
        self.details.configure(state='disabled')

    def _show_instructions(self):
        self._text('首飞标定\n\n1. 导入从起飞到最高点的气压和加速度记录，核对列、单位与加速度类型。'
                   '\n\n2. 有对时或机构动作记录时，在“事件时刻”填写对应的秒数。'
                   '\n\n3. 点击“标定并重算门限”。核对静压系数、推力曲线、延迟与拟合误差后，再选择是否应用。'
                   '\n\n仅应用标定会保留当前触发方式。若要重新计算门限和时间补偿，请先启用分离回收，'
                   '填写目标高度和伞参数，在“落点散布”中设置推力、燃时、风和静压偏差。')

    def _invalidate(self, *_):
        if self.result is not None:
            self.result = None
            self.preview.select(0)
            self.preview.tab(1, state='disabled')
            self.plot.delete('all')
            self._configure_buttons()
            self._show_instructions()
            self.status.set('导入设置已改变，请重新标定。')

    def _configure_buttons(self):
        busy = self.future is not None
        done = not busy and self.result is not None
        for button, enabled in ((self.browse_button, not busy), (self.run_button, self.path and not busy),
                                (self.events_button, self.path and not busy),
                                (self.cancel_button, busy and self.job == 'fit'),
                                (self.apply_button, done and self.result.get('trigger')),
                                (self.fit_only_button, done), (self.export_button, done)):
            button.state(['!disabled' if enabled else 'disabled'])
        self.correction_button.state(['disabled' if busy else '!disabled'])
        for key, widget in self.fields.items():
            widget.configure(state='disabled' if busy else 'normal' if key in _EVENTS else 'readonly')

    def _start(self, job, status, function, *args):
        self.job = job
        self.cancel.clear()
        self.status.set(status)
        self.future = self.executor.submit(function, *args)
        self._configure_buttons()
        self.poll_job = self.window.after(50, self._poll)

    def _poll(self):
        self.poll_job = None
        if self.closed:
            return
        self.display_gain_progress()
        if not self.future.done():
            self.poll_job = self.window.after(50, self._poll)
            return
        future, self.future = self.future, None
        try:
            value = future.result()
            if self.job == 'read':
                self._loaded(value)
            elif self.job == 'fit':
                from .port_fit import fit_summary
                if self.cancel.is_set():
                    raise ProjectError('已取消标定。')
                if self.options != self._options():
                    raise ProjectError('导入参数已改变，请重新标定。')
                self._text(fit_summary(value))
                self.result = value
                if value.get('samples'):
                    self.preview.tab(1, state='normal')
                    _draw_fit(self.plot, value['samples'])
                self.status.set('标定完成，尚未写入。应用会更新项目中的推力曲线、静压系数与可识别延迟，建议另存项目。')
            else:
                self.status.set('标定结果已导出至 '+self.export_dir)
        except Exception as exc:
            self.status.set('操作未完成，未修改项目。'+str(exc))
            if self.job != 'export':
                self._text(str(exc))
        finally:
            # A failed Future keeps this frame through its traceback. Drop the
            # cycle here so a later worker GC cannot release Tk variables.
            del future
            self._configure_buttons()

    def browse(self):
        path = filedialog.askopenfilename(parent=self.window, title='导入首飞记录',
                                         filetypes=[('传感器记录', '*.csv *.tsv *.txt'), ('所有文件', '*')])
        if path:
            self.load_path(path)

    def load_path(self, path):
        if self.closed or self.future is not None:
            return
        self._invalidate()
        self.path = None
        self.source_path = Path(path)
        self.file_label.set(self.source_path.name)
        self._start('read', '正在检查记录…', _inspect, self.source_path)

    def _loaded(self, info):
        self.path, self.source_hash = self.source_path, info['source_sha256']
        self.correct_raw.set(False)
        self.file_label.set(f"{info['source_name']} · {info['count']} 行 · {info['encoding']}")
        for key, variable in self.variables.items():
            variable.set('' if key in _EVENTS else _AUTO)
        columns = info['columns']
        for name, _, default, _ in _SIGNALS:
            self.fields[name+'_column'].configure(values=[_AUTO, *columns])
            if default in columns:
                self.variables[name+'_column'].set(default)
        self._show_instructions()
        self.tabs.select(0)
        self.status.set('请核对信号列与单位。若首飞记录有单独的事件时间，可在第二页补录。')

    def browse_events(self):
        path = filedialog.askopenfilename(parent=self.window, title='导入事件时刻',
                                          filetypes=[('事件记录', '*.json'), ('所有文件', '*')])
        if path:
            self.load_events(path)

    def load_events(self, path):
        if self.closed or self.future is not None or not self.path:
            return
        from .port_log import event_delays
        try:
            path = Path(path)
            if path.stat().st_size > 100_000:
                raise ProjectError('请导入仅含事件名和对应秒数的 JSON 文件。')
            events = json.loads(path.read_text(encoding='utf-8-sig'))
            event_delays(events)
            if not isinstance(events, dict) or not any(v not in ('', None) for v in events.values()):
                raise ProjectError('事件记录为空。')
        except (OSError, ValueError, ProjectError) as exc:
            messagebox.showerror('未导入事件时刻', str(exc), parent=self.window)
            return
        for name in _EVENTS:
            value = events.get(name)
            self.variables[name].set('' if value is None else str(value))
        self.status.set(f'已载入 {path.name}，请核对各事件与传感器记录是否使用同一时间原点。')

    def _options(self):
        options = {}
        events = {}
        for key, variable in self.variables.items():
            value = variable.get().strip()
            if key in _EVENTS:
                if value:
                    try:
                        number = float(value)
                        if not math.isfinite(number):
                            raise ValueError
                    except ValueError as exc:
                        raise ProjectError(_EVENTS[key]+'时刻须为有限秒数。') from exc
                    events[key] = number
            elif key == 'acceleration_kind':
                options[key] = _KINDS[value]
            elif value != _AUTO:
                options[key] = value
        if self.correct_raw.get():
            r = self.app.get_project()['recovery']
            if not r['accel_errors_enabled']:
                raise ProjectError('请先在分离回收页启用传感器误差并核对六面标定值。')
            if not (r['accel_cal_scale_pct'] or r['accel_cal_offset_mg']):
                raise ProjectError('六面标定值均为零，请先核对项目或取消校正。')
            options['accel_calibration'] = dict(scale_pct=r['accel_cal_scale_pct'], offset_mg=r['accel_cal_offset_mg'])
        return dict(options, events=events)

    def run(self):
        if self.closed or self.future is not None or not self.path:
            return
        self._invalidate()
        try:
            self.options = self._options()
            self.project = self.app.get_project()
            self.filepath = self.app.filepath
            self.configuration.set(_configuration(self.project))
        except ProjectError as exc:
            self.status.set(str(exc))
            return
        self._text('正在拟合首飞数据并尝试重算门限及时间补偿。可取消计算，项目保持不变。')
        self._start('fit', '正在标定…', _fit, self.project, self.path, self.options, self.source_hash,
                    self.cancel.is_set, self.gain_updates.put)

    def apply(self, include_trigger=True):
        if self.closed or self.future is not None or self.result is None:
            return
        try:
            from .port_fit import apply_port_fit
            project = self.current_project()
            if self.app.filepath != self.filepath:
                raise ProjectError('当前项目文件已改变，请重新标定。')
            updated = apply_port_fit(project, self.result, include_trigger=include_trigger)
            validate_project(updated)
            self.app.load_into_form(updated)
            self.app.dirty = True
            self.app._update_title()
            self.app.show_page('分离回收')
            self.app.status.set('首飞标定已应用，请核对参数并重新仿真，建议另存项目。')
            self.close()
        except Exception as exc:
            messagebox.showerror('无法应用首飞标定', str(exc), parent=self.window)

    def export(self):
        if self.closed or self.future is not None or self.result is None:
            return
        from .port_fit import export_port_fit
        target = filedialog.askdirectory(parent=self.window, title='导出首飞标定结果')
        if target:
            self.export_dir = target
            self._start('export', '正在导出标定结果…', export_port_fit, self.result, target)

    def close(self):
        if self.closed:
            return
        for variable in self.variables.values():
            for modes, callback in variable.trace_info():
                variable.trace_remove(modes, callback)
        super().close()
        self.variables.clear()
        self.fields.clear()
        self.scrollers.clear()
        for key, value in tuple(vars(self).items()):
            if isinstance(value, (tk.Variable, tk.Misc)):
                setattr(self, key, None)
        self.app = None
