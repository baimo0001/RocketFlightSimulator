"""Transactional Tk editor for the flight model and independent sections."""
from dataclasses import dataclass
import math
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import ui_style as ui
from .project import ProjectError, validate_project
from .rigid import DEFAULTS
from .section_model import section_config, section_defaults
from .terrain import Terrain, read_dem


RIGID_FIELDS = (
    ('roll_deg', '初始滚转角 / °'), ('spin_deg_s', '初始滚转角速度 / °/s'),
    ('roll_moment', '滚转力矩系数'), ('roll_damping', '滚转阻尼系数'),
    ('inertia_x_factor', 'X 轴惯量倍率'), ('inertia_y_factor', 'Y 轴惯量倍率'),
    ('inertia_z_factor', 'Z 轴惯量倍率'),
)
STAGE_FIELDS = (
    ('dry_mass_kg', '干质量 / kg'), ('propellant_mass_kg', '推进剂质量 / kg'),
    ('length_m', '级长 / m'), ('recovery_cda_m2', '回收 CdA / m²'),
)
DELAY_FIELDS = (
    ('separation_delay_s', '燃尽至分离 / s'), ('ignition_delay_s', '分离至下级点火 / s'),
)
RELEASE_FIELDS = (
    ('separation_time_s', '提前分离时刻 / s'), ('separation_speed_m_s', '相对分离速度 / m/s'),
    ('recovery_delay_s', '开伞延迟 / s'), ('recovery_inflation_s', '充伞时间 / s'),
)
TRIM_FIELDS = (
    ('dry_cg_m', '干重心 / m'), ('propellant_cg_m', '推进剂重心 / m'),
    ('thrust_tilt_east_deg', '东向推力偏角 / °'), ('thrust_tilt_north_deg', '北向推力偏角 / °'),
    ('thrust_offset_east_m', '东向推力偏心 / m'), ('thrust_offset_north_m', '北向推力偏心 / m'),
    ('drag_scale', '阻力倍率'),
)
SECTION_FIELDS = (
    ('length_m', '段长 / m'), ('angular_damping', '横向角阻尼'),
    ('roll_damping', '滚转阻尼系数'), ('roll_moment', '滚转力矩系数'),
    ('axial_cd', '轴向阻力系数'), ('normal_cd', '法向阻力系数'),
    ('cp_fraction', '压心位置比例'), ('attachment_fraction', '伞绳挂点比例'),
)
TRIGGERS = {'separation': '分离后', 'apogee': '助推级最高点后', 'none': '不开伞'}
SECTION_LABELS = {'booster': '助推级', 'upper': '独立上段', 'payload': '滑翔载荷'}


def _hint(parent, text):
    label = ttk.Label(parent, text=text, style='Subtitle.TLabel', wraplength=605, justify='left')
    label.pack(fill='x', pady=5)
    label.bind('<Configure>', lambda e: label.configure(wraplength=max(160, e.width-2)))
    return label


def _number(raw, label):
    try:
        value = float(raw)
        if math.isfinite(value):
            return value
    except ValueError:
        pass
    raise ProjectError(f'请为「{label}」填写有限数值。')


class NumberGrid(ttk.Frame):
    """An empty optional input means inherit, even if the displayed default later changes."""
    def __init__(self, parent, fields, data, defaults=None):
        super().__init__(parent)
        self.pack(fill='x', pady=3)
        self.variables, self.entries, self.hints = {}, {}, {}
        self.fields = fields
        self.optional = defaults is not None
        self.columnconfigure((1, 4), weight=1, uniform='number')
        for i, (key, label) in enumerate(fields):
            row, col = divmod(i, 2)
            col *= 3
            variable = self.variables[key] = tk.StringVar(self, str(data.get(key, '')))
            ttk.Label(self, text=label).grid(row=row, column=col, sticky='w', padx=(0, 7), pady=4)
            entry = self.entries[key] = ttk.Entry(self, textvariable=variable, width=9)
            entry.grid(row=row, column=col+1, sticky='ew', pady=4)
            if self.optional:
                hint = self.hints[key] = ttk.Label(self, style='Subtitle.TLabel')
                hint.grid(row=row, column=col+2, sticky='w', padx=(6, 15))
                self.default(key, defaults[key])
            else:
                self.columnconfigure(col+2, minsize=16)

    def default(self, key, value):
        self.hints[key].configure(text=value if isinstance(value, str) else f'默认 {value:.5g}')

    def read(self):
        values = {}
        for key, label in self.fields:
            raw = self.variables[key].get().strip()
            if raw or not self.optional:
                values[key] = _number(raw, label)
        return values

    def update_values(self, data):
        for key, var in self.variables.items():
            var.set(str(data.get(key, '')))


def _page(tabs, title, padding=10):
    page = ttk.Frame(tabs, padding=padding)
    tabs.add(page, text=title)
    return page


def _scroll_page(tabs, title):
    """Keep the action row outside the viewport on small displays and at large text sizes."""
    host = _page(tabs, title, 0)
    host.columnconfigure(0, weight=1)
    host.rowconfigure(0, weight=1)
    canvas = tk.Canvas(host, bg=ui.theme.PANEL, highlightthickness=0, width=1, height=1)
    canvas.grid(row=0, column=0, sticky='nsew')
    inner = ttk.Frame(canvas, padding=(13, 10))
    area = canvas.create_window(0, 0, window=inner, anchor='nw')
    vertical = ttk.Scrollbar(host, command=canvas.yview)
    horizontal = ttk.Scrollbar(host, orient='horizontal', command=canvas.xview)
    canvas.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)

    def layout(_):
        # Wrapped notes can still request the previous window width during a resize.
        # Use a font-scaled floor for controls rather than those stale text widths.
        w = int(612*getattr(tabs._root(), 'nebula_text_scale', 1.))
        h = inner.winfo_reqheight()
        if h > canvas.winfo_height():
            vertical.grid(row=0, column=1, sticky='ns')
        else:
            vertical.grid_remove()
        if w > canvas.winfo_width():
            horizontal.grid(row=1, column=0, sticky='ew')
        else:
            horizontal.grid_remove()
        width, height = max(w, canvas.winfo_width()), max(h, canvas.winfo_height())
        canvas.itemconfigure(area, width=width)
        canvas.configure(scrollregion=(0, 0, width, height))

    canvas.bind('<Configure>', layout)
    inner.bind('<Configure>', layout)
    # Unlike an app-wide wheel binding, this disappears with the dialog.
    return inner, canvas


@dataclass(frozen=True)
class Timing:
    start: float
    burnout: float | None
    release: float | None
    next_start: float | None
    deployment: float | None = None
    trigger: str = ''
    deferred: bool = False


def _burn_time(curve):
    """Match Motor.burnout_time, excluding trailing zero-only samples."""
    if (len(curve) < 3 or any(len(row) < 2 or not all(math.isfinite(x) and x >= 0. for x in row[:2])
                               for row in curve)
            or curve[0][0] or curve[0][1] or curve[-1][1]
            or any(a[0] >= b[0] for a, b in zip(curve, curve[1:], strict=False))):
        raise ProjectError('曲线应从 0 秒开始，时间递增，推力非负且首尾为零。')
    for i in range(len(curve)-2, 0, -1):
        if curve[i][1] > 0:
            return curve[i+1][0]
    raise ProjectError('推力曲线至少需要一个正推力采样点。')


def _schedule(stages, final_burn, rigid):
    """Nominal schedule, relative to launch. A released stage can still be burning."""
    start = 0.
    rows = []
    for index, stage in enumerate(stages, 1):
        try:
            burn = _burn_time(stage['curve'])
            early = stage.get('separation_time_s')
            if min(stage['separation_delay_s'], stage['ignition_delay_s'], stage.get('recovery_delay_s', 0.)) < 0.:
                raise ProjectError('分离、点火和开伞延迟不得为负。')
            if early is not None:
                if not rigid:
                    raise ProjectError('提前分离需要启用六自由度。')
                if not 0. < early < burn or stage['separation_delay_s']:
                    raise ProjectError(f'提前分离时刻须在 0 至 {burn:g} s 之间，燃尽至分离延迟须为零。')
            release = start + (early if early is not None else burn+stage['separation_delay_s'])
            ignition = release + stage['ignition_delay_s']
            trigger = stage.get('recovery_trigger', 'separation')
            requested = release + stage.get('recovery_delay_s', 0.)
            deployment = max(requested, start+burn) if trigger == 'separation' else None
            deferred = deployment is not None and deployment-requested > 1.e-10
            rows.append(Timing(start, start+burn, release, ignition, deployment, trigger, deferred))
            start = ignition
        except ProjectError as exc:
            raise ProjectError(f'第 {index} 级 · {exc}') from exc
    rows.append(Timing(start, start+final_burn if final_burn is not None else None, None, None))
    return rows


def _computed_duration(project):
    from .motor import build_motor
    return build_motor(project).burnout_time


class SectionEditor(ttk.Frame):
    """Overrides for one released body. Section defaults stay in the model layer."""
    def __init__(self, parent, project, name, stage=None):
        super().__init__(parent)
        self.pack(fill='x')
        self.project, self.name = project, name
        self.source = (stage.get('detached', {}) if stage is not None
                       else project['separation'].get(name+'_body', {}))
        self.keep_empty = not self.source and ('detached' in stage if stage is not None
                                                else name+'_body' in project['separation'])
        defaults = section_defaults(project, name, stage)
        labels = [field for field in SECTION_FIELDS if field[0] in defaults]
        self.grid_inputs = NumberGrid(self, labels, self.source, defaults)
        if name == 'booster':
            self.grid_inputs.entries['length_m'].state(['readonly'])
            self.sync_length(str(stage['length_m']))
        if name != 'payload':
            _hint(self, '压心和挂点从该段前端量起，0 为前端，1 为尾端。轴向与法向阻力系数用于该段独立飞行。')
        else:
            _hint(self, '滑翔机的水平空速和下沉率沿用“分离回收”的设置。此处设置独立段的长度与转动参数。')
        row = ttk.Frame(self)
        row.pack(fill='x', pady=3)
        ttk.Button(row, text='恢复本段默认值', command=self.clear).pack(side='left')
        ttk.Label(row, text='留空时使用旁边的默认值。', style='Subtitle.TLabel').pack(side='left', padx=8)
        self.keep_length = 'length_m' in self.source

    def sync_length(self, raw):
        self.grid_inputs.variables['length_m'].set(raw)
        self.grid_inputs.default('length_m', '同步级长')

    def clear(self):
        data = {}
        if self.name == 'booster':
            data['length_m'] = self.grid_inputs.variables['length_m'].get()
        self.grid_inputs.update_values(data)
        self.keep_length = False
        self.keep_empty = False

    def values(self, stage=None):
        values = self.grid_inputs.read()
        if stage is not None:
            if not self.keep_length:
                values.pop('length_m', None)
            section_config(self.project, self.name, dict(stage, detached=values))
        else:
            sep = dict(self.project['separation'], **{self.name+'_body': values})
            section_config(dict(self.project, separation=sep), self.name)
        return values


class StageEditor(ttk.Frame):
    """Keep a separate draft per stage so selecting another stage never commits partial edits."""
    def __init__(self, parent, dialog, cfg=None):
        super().__init__(parent)
        if cfg is None:
            cfg = dict(dry_mass_kg=.044, propellant_mass_kg=.012, length_m=.18, recovery_cda_m2=.039,
                       separation_delay_s=.1, ignition_delay_s=.12,
                       curve=[[0, 0], [.05, 18], [.2, 15], [.65, 13], [.75, 0]])
        self.source = cfg
        self.dialog = dialog
        project = dialog.original
        self.tabs = ttk.Notebook(self)
        self.tabs.pack(fill='x')
        main = _page(self.tabs, '级体与推力')
        self.basic = NumberGrid(main, STAGE_FIELDS, cfg)
        self._curve_controls(main, cfg)
        release = _page(self.tabs, '分离与开伞')
        self.delays = NumberGrid(release, DELAY_FIELDS, cfg)
        row = ttk.Frame(release)
        row.pack(fill='x', pady=3)
        ttk.Label(row, text='本级回收触发').pack(side='left', padx=(0, 9))
        self.trigger = tk.StringVar(self, cfg.get('recovery_trigger', 'separation'))
        self.keep_trigger = 'recovery_trigger' in cfg
        for key, label in TRIGGERS.items():
            ttk.Radiobutton(row, text=label, value=key, variable=self.trigger).pack(side='left', padx=(0, 12))
        self.release = NumberGrid(release, RELEASE_FIELDS, cfg, dict(
            separation_time_s='默认不提前', separation_speed_m_s=0., recovery_delay_s=0.,
            recovery_inflation_s=project['recovery']['inflation_time_s']))
        _hint(release, '提前分离时刻从本级点火起算，需启用六自由度。填写后燃尽至分离延迟自动归零，清空可恢复。'
                       '分离速度沿箭轴，开伞延迟从所选事件算起。若计划开伞时仍有余推，开伞将自动推迟至本级燃尽。')
        ttk.Button(release, text='清除分离与开伞选填项', command=self.reset_release).pack(anchor='w')
        trim = _page(self.tabs, '重心与偏差')
        trim_defaults = dict(project['attitude'], dry_cg_m=cfg['length_m']/2,
                             propellant_cg_m=cfg['length_m']/2, drag_scale=project['body']['drag_scale'])
        self.trim = NumberGrid(trim, TRIM_FIELDS, cfg, trim_defaults)
        _hint(trim, '重心从本级前端量起，留空时取级长的一半。推力偏角和偏心沿用发射条件的局部轴定义。'
                    '偏差与阻力倍率留空时继承工程设置。')
        ttk.Button(trim, text='全部恢复继承值', command=lambda: self.trim.update_values({})).pack(anchor='w')
        section = _page(self.tabs, '分离后姿态')
        self.detached = SectionEditor(section, project, 'booster', cfg)
        self.variables = {key: var for group in (self.basic, self.delays, self.release, self.trim)
                          for key, var in group.variables.items()}
        self.saved_delay = None
        self._early_changed()
        self.variables['separation_time_s'].trace_add('write', self._early_changed)
        self.variables['length_m'].trace_add('write', self._length_changed)
        for key in ('separation_delay_s', 'ignition_delay_s', 'separation_time_s', 'recovery_delay_s'):
            self.variables[key].trace_add('write', dialog.queue_preview)
        self.trigger.trace_add('write', dialog.queue_preview)

    def _early_changed(self, *_):
        early = self.variables['separation_time_s'].get().strip()
        delay = self.variables['separation_delay_s']
        entry = self.delays.entries['separation_delay_s']
        if early and self.saved_delay is None:
            self.saved_delay = delay.get()
            delay.set('0')
            entry.state(['disabled'])
        elif not early and self.saved_delay is not None:
            entry.state(['!disabled'])
            delay.set(self.saved_delay)
            self.saved_delay = None

    def _length_changed(self, *_):
        raw = self.variables['length_m'].get()
        self.detached.sync_length(raw)
        try:
            mid = _number(raw, '级长')/2
        except ProjectError:
            mid = '待定'
        for key in ('dry_cg_m', 'propellant_cg_m'):
            self.trim.default(key, mid)

    def reset_release(self):
        self.keep_trigger = False
        self.trigger.set('separation')
        self.release.update_values({})

    def _curve_controls(self, page, cfg):
        row = ttk.Frame(page)
        row.pack(fill='x', pady=3)
        ttk.Label(row, text='推力曲线   ·   每行填写时间 (s), 推力 (N)').pack(side='left')
        ttk.Button(row, text='导入 CSV…', command=self.import_curve).pack(side='right')
        body = ttk.Frame(page)
        body.pack(fill='x')
        body.columnconfigure((0, 2), weight=1, uniform='curve')
        self.curve = tk.Text(body, height=6, width=18, font=ui.DATA_FONT, undo=True,
                             bg=ui.theme.INPUT, fg=ui.theme.TEXT, insertbackground=ui.theme.ACCENT,
                             padx=9, pady=5, relief='solid', borderwidth=1)
        bar = ttk.Scrollbar(body, command=self.curve.yview)
        self.curve.configure(yscrollcommand=bar.set)
        self.curve.grid(row=0, column=0, sticky='nsew')
        bar.grid(row=0, column=1, sticky='ns')
        self.plot = tk.Canvas(body, width=150, height=91, bg=ui.theme.VIEW, highlightthickness=1,
                              highlightbackground=ui.theme.LINE)
        self.plot.grid(row=0, column=2, sticky='nsew', padx=(12, 0))
        self.plot.bind('<Configure>', lambda _: self.plot_curve())
        self._set_curve(cfg['curve'])
        self.curve.edit_reset()
        self.curve.edit_modified(False)
        self.curve.bind('<<Modified>>', self._curve_changed)
        _hint(page, 'CSV 使用 time_s、thrust_n 两列。时间从 0 秒递增，首尾推力为零。推进剂消耗按推力积分估算。')

    def _set_curve(self, rows):
        self.curve.replace('1.0', 'end', '\n'.join(f'{row[0]}, {row[1]}' for row in rows))

    def _curve_changed(self, _):
        if self.curve.edit_modified():
            self.curve.edit_modified(False)
            self.dialog.queue_preview()

    def curve_values(self):
        try:
            points = [[float(v) for v in row.replace('，', ',').split(',')]
                      for row in self.curve.get('1.0', 'end').splitlines() if row.strip()]
        except ValueError as exc:
            raise ProjectError('推力曲线每行需要两个逗号分隔的数值。') from exc
        if any(len(row) != 2 for row in points):
            raise ProjectError('推力曲线每行只填写时间和推力。')
        return points

    def import_curve(self):
        from .motor import read_curve
        path = filedialog.askopenfilename(parent=self.winfo_toplevel(), filetypes=[('推力 CSV', '*.csv')])
        if path:
            try:
                rows = read_curve(path)
                _burn_time(rows)
                self.curve.edit_separator()
                self._set_curve(rows)
                self.curve.edit_separator()
            except (OSError, ValueError) as exc:
                messagebox.showerror('无法导入推力', str(exc), parent=self.winfo_toplevel())

    def plot_curve(self):
        c = self.plot
        w, h = c.winfo_width(), c.winfo_height()
        c.delete('all')
        if w < 100 or h < 55:
            return
        try:
            values = self.curve_values()
            burn = _burn_time(values)
        except ValueError:
            c.create_text(w/2, h/2, text='请检查推力曲线', fill=ui.theme.WARNING, font=ui.SMALL_FONT)
            return
        peak = max(f for _, f in values)
        impulse = sum((a[1]+b[1])*.5*(b[0]-a[0]) for a, b in zip(values, values[1:], strict=False))
        c.create_text(9, 12, text=f'峰值 {peak:.5g} N    总冲 {impulse:.5g} N·s', anchor='w',
                      fill=ui.theme.TEXT, font=ui.SMALL_FONT)
        base = h-21
        points = [(9+t/values[-1][0]*(w-18), base-f/peak*(base-26)) for t, f in values]
        c.create_polygon(points, fill=ui.theme.SELECTED)
        c.create_line(points, width=2, fill=ui.theme.ACCENT)
        c.create_line(8, base, w-8, base, fill=ui.theme.LINE)
        c.create_text(8, h-10, text='0 s', anchor='w', fill=ui.theme.MUTED, font=ui.SMALL_FONT)
        c.create_text(w-8, h-10, text=f'燃尽 {burn:g} s', anchor='e', fill=ui.theme.MUTED, font=ui.SMALL_FONT)

    def timing_values(self):
        return dict(self.delays.read(), **self.release.read(), recovery_trigger=self.trigger.get(),
                    curve=self.curve_values())

    def values(self):
        # Only write explicit overrides. Inherited values must follow later project changes.
        cfg = dict(self.source)
        try:
            cfg.update(self.basic.read(), curve=self.curve_values())
            _burn_time(cfg['curve'])
        except ValueError:
            self.tabs.select(0)
            raise
        for tab, group in ((1, self.delays), (1, self.release), (2, self.trim)):
            try:
                values = group.read()
            except ValueError:
                self.tabs.select(tab)
                raise
            for key in group.variables:
                cfg.pop(key, None)
            cfg.update(values)
        cfg.pop('recovery_trigger', None)
        if self.keep_trigger or self.trigger.get() != 'separation':
            cfg['recovery_trigger'] = self.trigger.get()
        try:
            detached = self.detached.values(cfg)
        except ValueError:
            self.tabs.select(3)
            raise
        cfg.pop('detached', None)
        if detached or self.detached.keep_empty:
            cfg['detached'] = detached
        return cfg


class AdvancedDialog:
    def __init__(self, app):
        self.app = app
        self.revision = app.revision
        self.original = app.get_project(validate=False)
        self.preview_job = self.motor_job = self.motor_future = None
        self.history = []
        self.scrollers = []
        self.window = win = tk.Toplevel(app.root)
        win.withdraw()
        win.title('飞行模型与分级')
        win.transient(app.root)
        win.bind('<Escape>', lambda _: self.close())
        win.protocol('WM_DELETE_WINDOW', self.close)
        win.bind('<MouseWheel>', self._wheel)
        win.bind('<Button-4>', self._wheel)
        win.bind('<Button-5>', self._wheel)
        body = ttk.Frame(win, padding=(14, 12))
        body.pack(fill='both', expand=True)
        bar = ttk.Frame(body)
        bar.pack(side='bottom', fill='x', pady=(10, 0))
        ttk.Button(bar, text='应用到工程', command=self.apply, style='Primary.TButton').pack(side='right')
        ttk.Button(bar, text='取消', command=self.close).pack(side='right', padx=8)
        self.notice = ttk.Label(bar, style='Subtitle.TLabel', wraplength=430)
        self.notice.pack(side='left', fill='x', expand=True)
        self.notice.bind('<Configure>', lambda e: self.notice.configure(wraplength=max(130, e.width-10)))
        top = ttk.Frame(body)
        top.pack(fill='x', pady=(0, 10))
        self.rigid_on = tk.BooleanVar(win, 'rigid_body' in self.original)
        ttk.Checkbutton(top, text='启用六自由度', variable=self.rigid_on).pack(side='left')
        self.rigid_status = ttk.Label(top, style='Subtitle.TLabel')
        self.rigid_status.pack(side='left', padx=10)
        self.tabs = ttk.Notebook(body)
        self.tabs.pack(fill='both', expand=True)
        self._rigid_page()
        self._terrain_page()
        self._stages_page()
        self._sections_page()
        self.rigid_on.trace_add('write', self._toggle_rigid)
        self._toggle_rigid()
        width = min(910, win.winfo_screenwidth()-40)
        height = min(720, win.winfo_screenheight()-95)
        x = max(0, app.root.winfo_rootx()+(app.root.winfo_width()-width)//2)
        y = max(32, app.root.winfo_rooty()+(app.root.winfo_height()-height)//2)
        win.geometry(f'{width}x{height}+{x}+{y}')
        win.minsize(min(675, width), min(485, height))
        win.deiconify()
        win.grab_set()
        win.focus_set()

    def close(self):
        for job in (self.preview_job, self.motor_job):
            if job:
                self.window.after_cancel(job)
        if self.motor_future is not None:
            self.motor_future.cancel()
        self.app.advanced_window = None
        self.window.destroy()

    def _page(self, title):
        inner, canvas = _scroll_page(self.tabs, title)
        self.scrollers.append(canvas)
        return inner

    def _wheel(self, event):
        if isinstance(event.widget, (tk.Text, ttk.Combobox, ttk.Scrollbar)):
            return
        steps = (1 if event.num == 4 else -1) if event.num in (4, 5) else (
            int(event.delta) if sys.platform == 'darwin' else int(event.delta/120))
        self.scrollers[self.tabs.index('current')].yview_scroll(-steps, 'units')
        return 'break'

    def _rigid_page(self):
        page = self._page('整箭姿态')
        _hint(page, '姿态以四元数表示，独立积分三轴角速度。机体 Z 轴指向箭头，滚转绕 Z 轴按右手定则计。')
        self.rigid_grid = NumberGrid(page, RIGID_FIELDS, {**DEFAULTS, **self.original.get('rigid_body', {})})
        self.rigid = self.rigid_grid.variables
        _hint(page, '惯量倍率作用于随质量变化的估算值，1 表示保持原值。滚转力矩和阻尼系数均无量纲。')
        ttk.Button(page, text='恢复整箭默认值', command=lambda: self.rigid_grid.update_values(DEFAULTS)).pack(anchor='w')
        _hint(page, '助推器的气动与挂点参数在“多级动力 → 分离后姿态”中设置。独立上段和滑翔载荷在“独立回收段”中设置。')

    def _toggle_rigid(self, *_):
        enabled = self.rigid_on.get()
        for entry in self.rigid_grid.entries.values():
            entry.state(['!disabled' if enabled else 'disabled'])
        self.rigid_status.configure(text='整箭与各独立段分别求解姿态。' if enabled
                                    else '独立段姿态参数可预设，启用六自由度后生效。')
        self.queue_preview()

    def _terrain_page(self):
        page = self._page('复杂地形')
        self.terrain = self.original.get('terrain')
        _hint(page, '导入前填写发射点在源文件中的米制坐标。支持 ASCII Grid 或带表头 east_m,north_m,elevation_m 的完整 CSV 网格。')
        row = ttk.Frame(page)
        row.pack(fill='x', pady=3)
        self.origins = []
        for label in ('东 / m', '北 / m'):
            ttk.Label(row, text=label).pack(side='left')
            var = tk.StringVar(row, '0')
            self.origins.append(var)
            ttk.Entry(row, textvariable=var, width=11).pack(side='left', padx=(5, 12))
        ttk.Button(row, text='导入地形…', command=self.import_terrain).pack(side='left')
        ttk.Button(row, text='恢复平地', command=lambda: self.set_terrain(None)).pack(side='right')
        self.terrain_info = tk.StringVar(page)
        ttk.Label(page, textvariable=self.terrain_info).pack(anchor='w', pady=6)
        self.canvas = tk.Canvas(page, bg=ui.theme.VIEW, height=318, width=450,
                                highlightbackground=ui.theme.LINE, highlightthickness=1)
        self.canvas.pack(fill='both', expand=True)
        self.canvas.bind('<Configure>', lambda _: self._paint())
        self.set_terrain(self.terrain)
        _hint(page, '地形随工程保存，发射点归零，绝对海拔沿用发射条件。飞出网格时仿真终止。')

    def import_terrain(self):
        path = filedialog.askopenfilename(parent=self.window, filetypes=[
            ('米制地形', '*.csv *.asc *.grd *.txt'), ('所有文件', '*')])
        if path:
            try:
                east, north = (float(v.get()) for v in self.origins)
                self.set_terrain(read_dem(path, east, north))
            except (ValueError, OSError) as exc:
                messagebox.showerror('无法导入地形', str(exc), parent=self.window)

    def set_terrain(self, data):
        grid = Terrain(data, self.original['launch']['altitude_m']) if data is not None else None
        self.terrain, self.grid = data, grid
        if grid:
            self.low = min(map(min, grid.grid))-grid.origin
            self.terrain_info.set(f'{len(grid.x)} × {len(grid.y)} 节点   ·   东 {grid.x[0]:g} 至 {grid.x[-1]:g} m'
                                  f'   ·   北 {grid.y[0]:g} 至 {grid.y[-1]:g} m')
        else:
            self.terrain_info.set('平坦地面')
        self._paint()
        self._update_notice()

    def _paint(self):
        c, grid = self.canvas, self.grid
        w, h = c.winfo_width(), c.winfo_height()
        c.delete('all')
        if not grid or w < 250 or h < 70:
            c.create_text(w/2, h/2, fill=ui.theme.MUTED, text='导入后预览相对发射点的高程', font=ui.BODY_FONT)
            return
        # Sample in physical coordinates so irregular node spacing is respected.
        from PIL import Image, ImageTk
        dx, dy = grid.x[-1]-grid.x[0], grid.y[-1]-grid.y[0]
        scale = min((w-165)/dx, (h-14)/dy)
        sx, sy = max(1, round(dx*scale)), max(1, round(dy*scale))
        left, top = (w-140-sx)//2, (h-sy)//2
        span = max(grid.maximum-self.low, 1e-12)
        def color(value):
            f = (value-self.low)/span
            return (int(42+198*f), int(91+126*f), int(142-42*f))
        pixels = [color(grid.height(grid.x[0]+dx*i/95, grid.y[-1]-dy*j/95))
                  for j in range(96) for i in range(96)]
        raster = Image.new('RGB', (96, 96))
        raster.putdata(pixels)
        self.image = ImageTk.PhotoImage(raster.resize((sx, sy)), master=c)
        c.create_image(left, top, anchor='nw', image=self.image)
        x, y = left-sx*grid.x[0]/dx, top+sy*grid.y[-1]/dy
        c.create_oval(x-5, y-5, x+5, y+5, fill='#e43b2e', outline='white', width=2)
        for i, (text, fill) in enumerate([('↑ 北    → 东', ui.theme.TEXT),
                                          (f'高   {grid.maximum:.1f} m', '#efd564'),
                                          (f'低   {self.low:.1f} m', '#2a5b8e'),
                                          ('发射点', '#e43b2e')]):
            cy = h/2+(i-1.5)*min(30, h/4)
            c.create_rectangle(w-131, cy-5, w-121, cy+5, fill=fill, outline='')
            c.create_text(w-112, cy, text=text, fill=ui.theme.TEXT, font=ui.SMALL_FONT, anchor='w')

    def _sections_page(self):
        page = self._page('独立回收段')
        s = self.original['separation']
        _hint(page, '离体段的质量、重心及回收方式沿用主窗口的“分离回收”。本页只调整离体后的六自由度参数。')
        self.section_tabs = ttk.Notebook(page)
        self.section_tabs.pack(fill='x', pady=6)
        self.sections = {}
        for name in ('upper', 'payload'):
            frame = _page(self.section_tabs, SECTION_LABELS[name])
            active = s['enabled'] and (s['layout'] == 'split' if name == 'upper' else s['payload_mass_kg'] > 0)
            if active:
                note = f"当前质量 {s[name+'_mass_kg']*1000:g} g   ·   重心距头尖 {s[name+'_position_m']*1000:g} mm"
            elif name == 'upper':
                note = '当前没有独立上段。请在“分离回收”中启用分离回收并选择分离开伞。'
            else:
                note = '当前没有滑翔载荷。请在“分离回收”中启用分离回收并填写滑翔机质量。'
            ttk.Label(frame, text=note, style='Subtitle.TLabel' if active else 'Warning.TLabel').pack(anchor='w', pady=6)
            self.sections[name] = SectionEditor(frame, self.original, name)

    def _stages_page(self):
        page = self._page('多级动力')
        tools = ttk.Frame(page)
        tools.pack(fill='x', pady=(0, 6))
        self.picker = ttk.Combobox(tools, state='readonly', width=10)
        self.picker.pack(side='left', padx=(0, 5))
        self.picker.bind('<<ComboboxSelected>>', lambda _: self._show_stage(self.picker.current()))
        def button(text, command):
            control = ttk.Button(tools, text=text, command=command)
            control.pack(side='left', padx=2)
            return control
        self.add = button('添加助推级', self.add_stage)
        self.duplicate = button('复制', self.duplicate_stage)
        self.earlier = button('前移', lambda: self.move_stage(-1))
        self.later = button('后移', lambda: self.move_stage(1))
        self.remove = button('移除', self.remove_stage)
        self.undo = button('撤销级序修改', self.undo_order)
        self.clock = tk.Canvas(page, width=470, height=86, highlightthickness=1,
                               bg=ui.theme.VIEW, highlightbackground=ui.theme.LINE)
        self.clock.pack(fill='x', pady=(3, 0))
        self.clock.bind('<Configure>', lambda _: self.draw_clock())
        self.clock.bind('<Button-1>', self._pick_row)
        self.schedule = []
        self.clock_error = ''
        self.final_burn = None
        self.timing_hint = _hint(page, '时刻均从第一级点火起算。末级使用工程发动机。')
        self.stage_area = ttk.Frame(page)
        self.stage_area.pack(fill='x', pady=(4, 0))
        self.empty = ttk.Label(self.stage_area, text='当前为单级动力。添加助推级后，可编辑示例参数与推力曲线。',
                               style='Subtitle.TLabel')
        self.stages = [StageEditor(self.stage_area, self, cfg) for cfg in self.original.get('boosters', [])]
        if self.original['motor']['mode'] == 'curve':
            try:
                self.final_burn = _burn_time(self.original['motor']['curve'])
            except ProjectError:
                self.clock_error = '请在发动机页面检查末级推力曲线。'
        else:
            self.motor_future = self.app.preview_executor.submit(_computed_duration, self.original)
            self._poll_motor()
        self._show_stage(0)

    def _poll_motor(self):
        self.motor_job = None
        if not self.motor_future.done():
            self.motor_job = self.window.after(100, self._poll_motor)
            return
        try:
            self.final_burn = self.motor_future.result()
        except (ValueError, ArithmeticError):
            self.clock_error = '请在发动机页面检查末级内弹道设置。'
        self.queue_preview()

    def _show_stage(self, index):
        for child in self.stage_area.winfo_children():
            child.pack_forget()
        count = len(self.stages)
        index = max(0, min(index, count-1))
        for widget, enabled in ((self.add, count < 12), (self.duplicate, 0 < count < 12),
                                (self.earlier, index > 0), (self.later, index+1 < count),
                                (self.remove, count), (self.undo, self.history)):
            widget.state(['!disabled' if enabled else 'disabled'])
        self.picker.configure(values=[f'第 {i+1} 级' for i in range(count)])
        if count:
            self.picker.current(index)
            self.stages[index].pack(fill='x')
        else:
            self.picker.set('仅末级')
            self.empty.pack(pady=20)
        self.queue_preview()

    def _remember_order(self):
        self.history.append((self.stages.copy(), self.picker.current()))

    def undo_order(self):
        if self.history:
            self.stages, index = self.history.pop()
            self._show_stage(index)

    def add_stage(self):
        if len(self.stages) < 12:
            self._remember_order()
            self.stages.append(StageEditor(self.stage_area, self))
            self._show_stage(len(self.stages)-1)

    def duplicate_stage(self):
        index = self.picker.current()
        if index < 0 or len(self.stages) >= 12:
            return
        try:
            cfg = self.stages[index].values()
        except ValueError as exc:
            messagebox.showerror('请先检查本级参数', str(exc), parent=self.window)
            return
        self._remember_order()
        self.stages.insert(index+1, StageEditor(self.stage_area, self, cfg))
        self._show_stage(index+1)

    def move_stage(self, delta):
        index = self.picker.current()
        if index >= 0 and 0 <= index+delta < len(self.stages):
            self._remember_order()
            self.stages.insert(index+delta, self.stages.pop(index))
            self._show_stage(index+delta)

    def remove_stage(self):
        index = self.picker.current()
        if index >= 0:
            self._remember_order()
            self.stages.pop(index).pack_forget()
            self._show_stage(index)

    def queue_preview(self, *_):
        if self.preview_job is None:
            self.preview_job = self.window.after(45, self.refresh_preview)

    def refresh_preview(self):
        self.preview_job = None
        self._update_notice()
        if self.stages:
            self.stages[self.picker.current()].plot_curve()
        plans = []
        try:
            for index, stage in enumerate(self.stages, 1):
                try:
                    plans.append(stage.timing_values())
                except ProjectError as exc:
                    raise ProjectError(f'第 {index} 级 · {exc}') from exc
            self.schedule = _schedule(plans, self.final_burn, self.rigid_on.get())
            self.schedule_error = self.clock_error
        except ProjectError as exc:
            self.schedule = []
            self.schedule_error = str(exc)
        self.draw_clock()

    def _update_notice(self):
        active = self.rigid_on.get() or self.terrain is not None or self.stages
        attitude = self.original['attitude']
        if active and (attitude['physics'] != 'standard' or attitude['mode'] != 'B'):
            self.notice.configure(text='应用后，物理模型与姿态将切换为标准 B 档。', style='Warning.TLabel')
        else:
            self.notice.configure(text='应用后请保存项目。取消会放弃本次修改。', style='Subtitle.TLabel')

    def _pick_row(self, event):
        index = int(event.y/self.row_height)-1
        if 0 <= index < len(self.stages):
            self._show_stage(index)

    def draw_clock(self):
        c = self.clock
        width = c.winfo_width()
        self.row_height = height = max(25, int(25*getattr(self.app.root, 'nebula_text_scale', 1.)))
        c.delete('all')
        if width < 150:
            return
        if not self.schedule:
            c.configure(height=height*2)
            c.create_text(10, height, anchor='w', font=ui.SMALL_FONT, fill=ui.theme.WARNING,
                          width=width-20, text=getattr(self, 'schedule_error', '正在计算标称时序…'))
            return
        c.configure(height=(len(self.schedule)+1)*height)
        end = max([r.burnout or r.start for r in self.schedule]+[.01])
        margin = int(2.6*height)
        step = min(4*height, round(width*.132))
        plot_end = width-5*step-8
        for j, label in enumerate(('点火 / s', '燃尽 / s', '分离 / s', '下级点火 / s', '开伞 / s')):
            c.create_text(width-(4-j)*step-10, height/2, anchor='e', text=label,
                          fill=ui.theme.MUTED, font=ui.SMALL_FONT)
        c.create_text(10, height/2, anchor='w', text='标称时序', fill=ui.theme.MUTED, font=ui.SMALL_FONT)
        def x(t):
            return margin+(plot_end-margin)*t/end
        for i, row in enumerate(self.schedule):
            y = (i+1.5)*height
            chosen = self.picker.current() == i
            if chosen:
                c.create_rectangle(0, y-height/2, width, y+height/2, fill=ui.theme.SELECTED, outline='')
            c.create_text(10, y, anchor='w', text='末级' if row.release is None else f'第 {i+1} 级',
                          fill=ui.theme.ACCENT if chosen else ui.theme.TEXT, font=ui.SMALL_FONT)
            c.create_line(margin, y, plot_end, y, fill=ui.theme.LINE)
            if row.burnout is not None:
                stop = min(row.release, row.burnout) if row.release is not None else row.burnout
                c.create_rectangle(x(row.start), y-4, x(stop), y+4, fill=ui.theme.ACCENT, outline='')
                if stop < row.burnout:
                    c.create_rectangle(x(stop), y-4, x(row.burnout), y+4, fill=ui.theme.WARNING, outline='')
            if row.release is not None:
                c.create_line(x(row.release), y-8, x(row.release), y+8, width=2, fill=ui.theme.TEXT)
            for j, value in enumerate((row.start, row.burnout, row.release, row.next_start, row.deployment)):
                text = f'{value:.3f}' if value is not None else '—'
                if j == 4:
                    text = {'apogee': '最高点后', 'none': '不开伞'}.get(row.trigger, text)
                    if row.deferred:
                        text += '*'
                c.create_text(width-(4-j)*step-10, y, anchor='e', text=text, font=ui.SMALL_FONT, fill=ui.theme.TEXT)
        hint = '点击行选择助推级。蓝色为分离前燃烧，棕色为分离后余推，竖线为分离。末级沿用工程发动机。'
        if any(row.deferred for row in self.schedule):
            hint += ' * 开伞已延至本级燃尽。'
        self.timing_hint.configure(text=self.schedule_error or hint)

    def _read(self):
        if self.app.busy or self.revision != self.app.revision:
            raise ProjectError('工程已变更或正在仿真，请关闭窗口后重新打开。')
        project = self.app.get_project(validate=False)
        for key in ('rigid_body', 'terrain', 'boosters'):
            project.pop(key, None)
        if self.rigid_on.get():
            from .rigid import validate
            try:
                values = self.rigid_grid.read()
                validate(values)
            except ValueError:
                self.tabs.select(0)
                raise
            original = self.original.get('rigid_body', DEFAULTS)
            project['rigid_body'] = {k: v for k, v in values.items() if k in original or v != DEFAULTS[k]}
        if self.terrain is not None:
            project['terrain'] = self.terrain
        if self.stages:
            project['boosters'] = []
            for index, stage in enumerate(self.stages):
                try:
                    project['boosters'].append(stage.values())
                except ValueError as exc:
                    self.tabs.select(2)
                    self._show_stage(index)
                    raise ProjectError(f'第 {index+1} 级 · {exc}') from exc
        for index, (name, editor) in enumerate(self.sections.items()):
            try:
                values = editor.values()
            except ValueError as exc:
                self.tabs.select(3)
                self.section_tabs.select(index)
                raise ProjectError(f'{SECTION_LABELS[name]} · {exc}') from exc
            project['separation'].pop(name+'_body', None)
            if values or editor.keep_empty:
                project['separation'][name+'_body'] = values
        if any(k in project for k in ('rigid_body', 'terrain', 'boosters')):
            project['attitude'].update(mode='B', physics='standard')
        validate_project(project)
        return project

    def apply(self):
        app = self.app
        try:
            p = self._read()
        except (ValueError, ArithmeticError) as exc:
            messagebox.showerror('请检查飞行模型', str(exc), parent=self.window)
            return
        if p != self.original:
            # Preserve untouched fields, including text precision and undo history.
            app.project = p
            app.loading = True
            try:
                app._advanced_summary(p)
                for key in ('mode', 'physics'):
                    path = 'attitude.'+key
                    app.variables[path].set(app.fields[path][1][p['attitude'][key]])
            finally:
                app.loading = False
            app.invalidate()
        self.close()
