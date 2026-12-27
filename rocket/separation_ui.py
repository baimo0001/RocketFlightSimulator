"""Separation form and background comparison of altitude / parachute choices."""
from concurrent.futures import ThreadPoolExecutor
import csv
import math
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import ui_style as ui
from .project import ProjectError, validate_project
from .report import RECOVERY_LAYOUTS


def _note(parent, text):
    label = ttk.Label(parent, text=text, style='Subtitle.TLabel', wraplength=400)
    label.pack(fill='x', pady=(0, 10))
    label.bind('<Configure>', lambda event: label.configure(wraplength=max(1, event.width)))


def _masses_g(project):
    motor = project['motor']
    propellant = motor['propellant_mass_kg']
    if motor['mode'] == 'computed':
        from .motor import grain_state
        grain = motor['grain']
        propellant = grain_state(grain, 0.)['volume_m3'] * grain['density_kg_m3']
    body = sum(p['mass_kg'] for p in project['body']['parts'])
    boosters = sum(s['dry_mass_kg'] + s['propellant_mass_kg'] for s in project.get('boosters', ()))
    return body * 1000, motor['dry_mass_kg'] * 1000, propellant * 1000, boosters * 1000


def mass_description(project):
    body, dry, fuel, boosters = _masses_g(project)
    if boosters:
        return (f'起飞质量 {body+dry+fuel+boosters:.7g} g = 末级部件 {body:.7g} g + '
                f'末级发动机干重 {dry:.7g} g + 末级推进剂 {fuel:.7g} g + '
                f'{len(project["boosters"])} 个助推级（含推进剂）{boosters:.7g} g')
    return (f'起飞质量 {body+dry+fuel:.7g} g = 部件 {body:.7g} g + '
            f'发动机干重 {dry:.7g} g + 推进剂 {fuel:.7g} g')


def _configuration(project):
    layout = RECOVERY_LAYOUTS[project['separation']['layout']]
    return f'{layout}  ·  起飞质量 {sum(_masses_g(project)):.7g} g'


def _mirror(app, group, path):
    """Share one value with the regular recovery controls, including after a reload."""
    _, choices, _, _, label, _ = app.fields[path]
    if choices:
        control = ttk.Combobox(group, textvariable=app.variables[path],
                               values=list(choices.values()), state='readonly')
    else:
        control = ttk.Entry(group, textvariable=app.variables[path])
    ui.form_row(group, ttk.Label(group, text=label), control)
    control.bind('<FocusIn>', lambda event: app._reveal_field(control))


def _layout_preview(app, parent):
    """Small, non-scale diagram of the connections after the chute opens."""
    frame = ttk.Frame(parent)
    frame.pack(fill='x', pady=(0, 8))
    canvas = tk.Canvas(frame, width=220, height=100, bg=ui.theme.VIEW, highlightthickness=0)
    canvas.pack(side='left', padx=(0, 12))
    note = ttk.Label(frame, wraplength=180, style='Subtitle.TLabel')
    note.pack(side='left', expand=True, fill='x')
    note.bind('<Configure>', lambda e: note.configure(wraplength=max(100, e.width)))
    app.recovery_preview = canvas
    accent, green = ui.theme.ACCENT, ui.theme.GREEN

    def canopy(x, anchor_x, y, color):
        for dx in (-34, -12, 12, 34):
            canvas.create_line(x+dx, 34, anchor_x, y, fill=color)
        canvas.create_arc(x-34, 7, x+34, 61, start=0, extent=180, style='chord',
                          fill=ui.theme.SURFACE, outline=color, width=2, tags='canopy')
        canvas.create_arc(x-13, 7, x+13, 61, start=0, extent=180, style='chord',
                          fill=ui.theme.SELECTED, outline=color)

    def nose(x, color):
        canvas.create_polygon(x, 68, x-30, 76, x, 84, outline=color,
                              fill=ui.theme.SELECTED, width=2, tags='nose')

    def tube(x, end, color, tail=True):
        if tail:
            canvas.create_polygon(end-25, 68, end, 58, end, 94, end-25, 84,
                                  outline=color, fill=ui.theme.SELECTED, width=2)
        canvas.create_rectangle(x, 68, end, 84, fill=ui.theme.SURFACE, outline=color, width=2)

    def draw(*_):
        canvas.delete('all')
        layout = app.variables['separation.layout'].get()
        if layout == RECOVERY_LAYOUTS['split']:
            nose(48, green)
            tube(48, 88, green, tail=False)
            tube(128, 200, accent)
            canopy(60, 60, 68, green)
            canopy(154, 154, 68, accent)
            text = '上段和下段完全分离。上段使用独立伞，下段由首伞回收。'
        elif layout == RECOVERY_LAYOUTS['top']:
            nose(54, green)
            tube(109, 198, accent)
            canopy(83, 83, 62, accent)
            canvas.create_line(54, 76, 83, 62, 109, 76, fill=green, width=2, tags='tether')
            text = '头锥移开或箭身中开。伞从开口拉出，两部分保持系留。'
        else:
            nose(54, accent)
            tube(54, 198, accent)
            canopy(120, 109, 68, accent)
            canvas.create_rectangle(96, 65, 122, 77, fill=ui.theme.SELECTED,
                                    outline=green, width=2, tags='hatch')
            text = '伞从侧舱弹出，头锥与箭身保持连接，一起回收。'
        if not app.variables['separation.enabled'].get():
            text = '当前构型仅供预览。勾选“启用分离回收”后生效。'
        note.configure(text=text)
    app.variables['separation.layout'].trace_add('write', draw)
    app.variables['separation.enabled'].trace_add('write', draw)


def _sensor_controls(app, parent):
    group = app._group(parent, '定高采样与计时')
    presets = ttk.Menubutton(group, text='选择采样方式 ▾')
    menu = tk.Menu(presets, tearoff=False)
    presets.configure(menu=menu)
    app.sensor_presets = menu
    ui.form_row(group, ttk.Label(group, text='仅更新频率、窗口和确认帧数'), presets)
    keys = ('sample_hz', 'average_samples', 'confirm_samples')

    def set_sampling(hz, average, confirm):
        for name, value in zip(keys, (hz, average, confirm), strict=True):
            app.variables['recovery.' + name].set(str(value))

    for title, hz, average, confirm in (
        ('连续判定', 0, 1, 1), ('50 Hz · 单帧', 50, 1, 1),
        ('50 Hz · 连续 3 帧', 50, 1, 3), ('50 Hz · 5 点平均', 50, 5, 1),
        ('50 Hz · 10 点平均', 50, 10, 1)
    ):
        menu.add_command(label=title, command=lambda f=hz, n=average, k=confirm: set_sampling(f, n, k))
    for name, title in (('sample_hz', '采样频率 / Hz（0 连续判定）'),
                        ('average_samples', '滑动平均窗口 / 帧'),
                        ('confirm_samples', '连续过线确认 / 帧'),
                        ('sample_noise_m', '逐帧噪声 σ / m（仅散布）'),
                        ('filter_delay_s', '额外滤波延迟 / ms（定高）'),
                        ('liftoff_delay_s', '起飞检测延迟 / ms（补偿、定时、兜底）')):
        app._field(group, 'recovery.' + name, title, factor=1000 if name.endswith('_s') else 1)
    app.sensor_hint = tk.StringVar(parent)
    hint = ttk.Label(parent, textvariable=app.sensor_hint, wraplength=400, style='Subtitle.TLabel')
    hint.pack(fill='x', pady=(0, 4))
    hint.bind('<Configure>', lambda e: hint.configure(wraplength=max(1, e.width)))

    def describe(*_):
        try:
            hz, n, k = (float(app.variables['recovery.' + name].get()) for name in keys)
            if not (hz >= 0 and n >= 1 and k >= 1 and n.is_integer() and k.is_integer()):
                raise ValueError
        except ValueError:
            app.sensor_hint.set('频率须非负，平均窗口和确认帧数须为正整数。')
            return
        if not hz:
            app.sensor_hint.set('连续判定不使用逐帧噪声、滑动平均或连续帧确认。')
            return
        lag = ((n-1)/2 + k-1)*1000/hz
        app.sensor_hint.set(f'匀速、无噪声且已解锁时，采样和确认约滞后 {lag:.1f}–{lag+1000/hz:.1f} ms。')

    for key in keys:
        app.variables['recovery.' + key].trace_add('write', describe)
    _note(parent, '芯片等剩余滞后填入额外滤波延迟，勿再计入机构延迟。单次仿真用标称读数，'
                  '散布可同时加入逐帧噪声和每次飞行的固定偏差。')


def _time_controls(app, parent):
    from .port_ui import open_port_calibration
    from .accel_ui import sensor_controls

    app.port_calibrate_button = ttk.Button(parent, text='首飞气压与加速度标定…',
                                           command=lambda: app._guard(lambda: open_port_calibration(app)))
    app.port_calibrate_button.pack(anchor='w', pady=(0, 6))
    group = app._group(parent, '上升定高 · 时间补偿与静压')
    app._field(group, 'recovery.time_gain_m_s', '补偿系数 k / (m/s)（0 关闭）')
    app._field(group, 'recovery.time_reference_s', '基准判定时间 t₀ / s')
    app._field(group, 'recovery.static_pressure_cp', '静压误差系数 Cp（正值使高度偏低）')
    group = app._group(parent, '可选 · 惯性辅助减小静压影响')
    for name, label in (('inertial_weight', '惯性权重 0–1（0 关闭）'),
                        ('inertial_lead_s', '速度预测时间 / s')):
        app._field(group, 'recovery.' + name, label)
    app._field(group, 'recovery.inertial_skew_s', '惯性相对气压延迟 / ms', factor=1000)
    app._field(group, 'recovery.inertial_skew_std_s', '飞行间时间差 σ / ms', factor=1000)
    _note(parent, '需扣除重力的垂向加速度和起飞前缓存。正值表示惯性数据较旧，负值表示气压数据较旧。'
                  '只填对齐后剩余时间差。两路共同等待时间填在额外滤波延迟。修改后请重新联合标定。')
    sensor_controls(app, parent)
    app.time_hint = tk.StringVar(parent)
    hint = ttk.Label(parent, textvariable=app.time_hint, wraplength=400)
    hint.pack(fill='x', pady=(0, 6))
    hint.bind('<Configure>', lambda e: hint.configure(wraplength=max(1, e.width)))

    def describe(*_):
        mode = app.variables['recovery.mode'].get()
        choices = app.fields['recovery.mode'][1]
        if mode == choices['apogee']:
            app.time_hint.set('最高点模式不按定高触发。采样频率大于 0 时，可导出上升至最高点的传感器记录。')
            return
        if mode != choices['ascent_altitude']:
            app.time_hint.set('选择“上升定高”后启用门限判定。')
            return
        try:
            h, k, t = (float(app.variables['recovery.' + name].get())
                       for name in ('deploy_altitude_m', 'time_gain_m_s', 'time_reference_s'))
            if not all(map(math.isfinite, (h, k, t))) or h < 0 or t < 0:
                raise ValueError
        except ValueError:
            app.time_hint.set('请核对首伞触发高度、补偿系数和基准判定时间。')
            return
        if k:
            sign = '+' if k > 0 else '−'
            app.time_hint.set(f'门限 / m = {h:.7g} {sign} {abs(k):.7g} × (t − {t:.7g})。'
                              f'晚 0.1 s，门限变化 {k*.1:+.3g} m。')
        else:
            app.time_hint.set(f'当前使用固定门限 {h:.7g} m。')

    for key in ('mode', 'deploy_altitude_m', 'time_gain_m_s', 'time_reference_s'):
        app.variables['recovery.' + key].trace_add('write', describe)
    _note(parent, '基准门限 h₀ 使用首伞触发高度。t 从检测到起飞计至当前判定时刻，'
                  '不含额外滤波延迟和机构延迟。')
    actions = ttk.Frame(parent)
    actions.pack(fill='x', pady=(0, 10))
    app.gain_calibrate_button = ttk.Button(actions, text='联合标定时间补偿…',
                                           command=lambda: app._guard(lambda: open_time_calibration(app)))
    app.gain_calibrate_button.pack(side='left')

    def reset():
        for key in ('time_gain_m_s', 'time_reference_s'):
            app.variables['recovery.' + key].set('0')

    app.gain_reset_button = ttk.Button(actions, text='清零补偿', command=reset)
    app.gain_reset_button.pack(side='left', padx=6)


def build_page(app):
    page = app.pages['分离回收']
    bar = ttk.Frame(page)
    bar.pack(fill='x', pady=(0, 6))
    ttk.Label(bar, text='分离回收', style='PanelTitle.TLabel').pack(side='left')
    ttk.Button(bar, text='反算触发高度与比较伞面积…', command=app.open_recovery_search,
               style='Primary.TButton').pack(side='right')
    ttk.Button(bar, text='场地规则档案…', command=app.edit_site_rules).pack(side='right', padx=8)
    ttk.Button(bar, text='独立段姿态…', command=lambda: app.open_advanced(3)).pack(side='right')
    columns = ttk.Frame(page)
    columns.pack(expand=True, fill='both')
    columns.rowconfigure(0, weight=1)
    panes = []
    for i in range(2):
        columns.columnconfigure(i, weight=1, uniform='separation')
        pane = ttk.Frame(columns)
        pane.grid(row=0, column=i, padx=(8 if i else 0, 0), sticky='nsew')
        panes.append(app._scroll(pane))
    left, right = panes

    app.recovery_masses = tk.StringVar(page)
    summary = ttk.Label(left, textvariable=app.recovery_masses, wraplength=400)
    summary.pack(fill='x', pady=(0, 4))
    summary.bind('<Configure>', lambda e: summary.configure(wraplength=max(1, e.width)))
    actions = ttk.Frame(left)
    actions.pack(fill='x', pady=(0, 6))
    ttk.Button(actions, text='填写部件质量', command=lambda: app.open_component('mass')).pack(side='left')
    ttk.Button(actions, text='发动机与推力', command=lambda: app.show_page('发动机')).pack(side='left', padx=4)
    ttk.Button(actions, text='按实称起飞质量换算…', command=app.edit_liftoff_mass).pack(side='left')
    group = app._group(left, '开伞构型与目标高度')
    app._field(group, 'separation.enabled', '启用分离回收', boolean=True)
    app._field(group, 'separation.layout', '开伞方式', choices=RECOVERY_LAYOUTS)
    app._field(group, 'separation.heading_deg', '航向及侧出方向 / °（北起顺时针）')
    app._field(group, 'separation.canopy_speed_m_s', '伞包出舱相对速度 / m/s')
    app._field(group, 'separation.target_m', '目标最高点 / m（用于方案比较）')
    _note(left, '请按实测填写质量和推力曲线，选定开伞方式。两段分别回收时取箭体两段的最高点。'
                '更改质量、构型或目标后需重新反算或标定。')
    group = app._group(left, '首伞 · 与仿真条件同步')
    for key in ('mode', 'deploy_altitude_m', 'timer_s', 'fallback_s', 'sensor_bias_m',
                'delay_s', 'inflation_time_s', 'area_m2', 'drag_coefficient', 'opening_coefficient'):
        _mirror(app, group, 'recovery.' + key)
    _mirror(app, group, 'motor.ejection_delay_s')
    _note(left, '上升定高和起飞后定时均在燃尽且离轨后解锁。定高与定时兜底中先发出的指令生效，经过机构延迟后开始充伞。')
    group = app.recovery_limit_group = app._group(left, '开伞冲击估算 · 填 0 表示未提供许用载荷')
    app._field(group, 'separation.line_limit_n', '伞绳系统许用载荷 / N')
    app._field(group, 'separation.bay_limit_n', '伞舱许用载荷 / N')
    _note(left, '在“场地规则档案”中可载入“上升段示例”。复核后点击“应用到项目”才会替换原档案。')

    _layout_preview(app, right)
    _time_controls(app, right)
    _sensor_controls(app, right)
    group = app._group(right, '仅分离开伞 · 上段独立伞降')
    app._field(group, 'separation.upper_mass_kg', '上段质量 / g（不含滑翔机）', factor=1000)
    app._field(group, 'separation.upper_position_m', '上段重心距头尖 / mm', factor=1000)
    app._field(group, 'separation.split_area_m2', '上段伞面积 / m²')
    app._field(group, 'separation.split_cd', '上段伞阻力系数 Cd')
    ttk.Button(right, text='上段长度、压心与姿态…',
               command=lambda: app.open_advanced(3, section=0)).pack(anchor='w')
    _note(right, '质量分项应已包含独立上段和滑翔机。此页指定分离时扣除的质量及其位置，避免重复计入。')
    group = app._group(right, '分离初速度')
    app._field(group, 'separation.ejection_speed_m_s', '分离相对速度 / m/s（按实测填写）')
    _note(right, '分离速度作用于滑翔机，未带滑翔机时只作用于独立上段。'
                 '伞包出舱速度只用于估算出舱空速和动压，不改变轨迹及开伞载荷。')
    group = app._group(right, '可选滑翔机 · 首伞开伞时释放')
    app._field(group, 'separation.payload_mass_kg', '滑翔机质量 / g（0 表示无）', factor=1000)
    app._field(group, 'separation.payload_position_m', '滑翔机重心距头尖 / mm', factor=1000)
    app._field(group, 'separation.sink_m_s', '稳定下沉率 / m/s')
    app._field(group, 'separation.glide_m_s', '水平滑翔空速 / m/s')
    ttk.Button(right, text='滑翔载荷长度与姿态…',
               command=lambda: app.open_advanced(3, section=1)).pack(anchor='w')


def _numbers(raw, label):
    try:
        values = list(dict.fromkeys(float(item) for item in raw.replace('，', ',').split(',')))
        if all(math.isfinite(value) and value > 0 for value in values):
            return values
    except ValueError:
        pass
    raise ProjectError(f'{label}需要用逗号分隔的有限正数。')


_COLUMNS = (
    ('target_m', '目标高度 / m', '.2f'),
    ('area_m2', '首伞面积 / m²', '.5g'),
    ('trigger_m', '基准门限 h₀ / m', '.5f'),
    ('mean_height_m', '平均最高点 / m', '.2f'),
    ('mean_error_m', '平均绝对误差 / m', '.2f'),
    ('mean_drift_m', '最远漂移均值 / m', '.2f'),
    ('mean_load_n', '最大载荷均值 / N', '.2f'),
    ('miss_fraction', '未开伞比例', '.1%'),
)


class _ProjectWindow:
    """Track an editor until it is applied or its parent is closed."""

    def __init__(self, app):
        self.app = app
        self.window = tk.Toplevel(app.root)
        self.window.protocol('WM_DELETE_WINDOW', self.close)
        self.closed = False

    def current_project(self):
        project = self.app.get_project()
        if self.app.busy or project != self.project:
            raise ProjectError('仿真进行中或项目已更改，请待仿真完成后重新计算。')
        return project

    def close(self):
        if not self.closed:
            self.closed = True
            self.window.destroy()
            self.app.analysis_windows.remove(self)


class _RecoveryWindow(_ProjectWindow):
    """A single background calculation, with Tk updates only on the UI thread."""

    def __init__(self, app):
        super().__init__(app)
        self.future = self.poll_job = None
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='separation')
        self.cancel = threading.Event()
        self.gain_updates = queue.SimpleQueue()

    def display_gain_progress(self):
        while not self.gain_updates.empty():
            self.status.set(self.gain_updates.get_nowait())

    def apply_values(self, row, fields):
        self.current_project()
        values = self.app.variables
        values['recovery.mode'].set(self.app.fields['recovery.mode'][1]['ascent_altitude'])
        for path, key in fields:
            values[path].set(f'{row[key]:.10g}')
        self.app.show_page('分离回收')
        self.close()

    def close(self):
        if self.closed:
            return
        self.cancel.set()
        if self.poll_job is not None:
            self.window.after_cancel(self.poll_job)
        self.executor.shutdown(wait=False, cancel_futures=True)
        super().close()


class MeasuredMassWindow(_ProjectWindow):
    """Reconcile one unknown part with a weighed stack. Keep the parts table authoritative."""

    def __init__(self, app, project):
        super().__init__(app)
        self.project = project
        self.window.title('按实称起飞质量换算')
        pane = ttk.Frame(self.window, padding=16)
        pane.pack(fill='both', expand=True)
        ttk.Label(pane, text=mass_description(project), wraplength=490).pack(anchor='w', pady=(0, 8))
        _note(pane, '填入包含全部动力级、推进剂、伞和载荷的整箭质量。'
                    '仅在其余质量均已知时使用。选中部件的重心位置和尺寸保持不变。')
        group = ttk.Frame(pane)
        group.pack(fill='x')
        self.target = tk.StringVar(pane)
        self.selected = tk.StringVar(pane)
        entry = ttk.Entry(group, textvariable=self.target)
        ui.form_row(group, ttk.Label(group, text='实称起飞质量 / g'), entry)
        names = [f"{i} · {p['name']}" for i, p in enumerate(project['body']['parts'], 1)]
        self.choice = ttk.Combobox(group, values=names, state='readonly', textvariable=self.selected)
        label = '质量待定的末级部件' if project.get('boosters') else '质量待定的部件'
        ui.form_row(group, ttk.Label(group, text=label), self.choice)
        self.preview = tk.StringVar(pane)
        ttk.Label(pane, textvariable=self.preview, wraplength=490).pack(fill='x', pady=8)
        self.apply_button = ttk.Button(pane, text='仅更新选中部件', command=self.apply, style='Primary.TButton')
        self.apply_button.pack(side='right')
        ttk.Button(pane, text='取消', command=self.close).pack(side='right', padx=8)
        for variable in (self.target, self.selected):
            variable.trace_add('write', self.update_preview)
        self.update_preview()
        entry.focus_set()

    def update_preview(self, *_):
        self.apply_button.state(['disabled'])
        i = self.choice.current()
        try:
            total = float(self.target.get())
            if i < 0 or not math.isfinite(total) or total <= 0:
                raise ValueError
        except ValueError:
            self.preview.set('请输入正数并选择一个部件。')
            return
        before = self.project['body']['parts'][i]['mass_kg'] * 1000
        mass = total - (sum(_masses_g(self.project)) - before)
        if mass <= 0:
            self.preview.set('实称质量须大于其余部件及所有动力级的质量之和。')
            return
        self.mass_g = f'{mass:.10g}'
        self.preview.set(f'{self.selected.get()}   {before:.10g} g → {self.mass_g} g。更新后请重新反算或标定。')
        self.apply_button.state(['!disabled'])

    def apply(self):
        if self.closed or self.apply_button.instate(['disabled']):
            return
        i = self.choice.current()
        try:
            project = self.current_project()
            project['body']['parts'][i]['mass_kg'] = float(self.mass_g) / 1000
            validate_project(project)
        except ProjectError as exc:
            messagebox.showerror('无法更新质量', str(exc), parent=self.window)
            return
        table = self.app.parts_text
        rows = [(n, line) for n, line in enumerate(table.get('1.0', 'end').splitlines(), 1) if line.strip()]
        n, line = rows[i]
        values = line.split(',')
        values[1] = ' ' + self.mass_g
        table.replace(f'{n}.0', f'{n}.end', ','.join(values))
        self.app.invalidate()
        self.close()


def open_time_calibration(app):
    for window in app.analysis_windows:
        if isinstance(window, TimeCalibrationWindow) and not window.closed:
            window.window.lift()
            return window
    project = app.get_project()
    if not project['separation']['enabled']:
        raise ProjectError('请先启用分离回收并设置目标最高点和首伞面积。')
    window = TimeCalibrationWindow(app, project)
    app.analysis_windows.append(window)
    return window


class TimeCalibrationWindow(_RecoveryWindow):
    """Fit to the current project's target and area, preview, then explicitly apply."""

    def __init__(self, app, project):
        super().__init__(app)
        self.project = project
        self.row = None
        self.window.title('上升定高 · 时间补偿标定')
        pane = ttk.Frame(self.window, padding=16)
        pane.pack(expand=True, fill='both')
        target = project['separation']['target_m']
        area = project['recovery']['area_m2']
        ttk.Label(pane, style='PanelTitle.TLabel',
                  text=f'目标最高点 {target:g} m  ·  首伞面积 {area:g} m²').pack(anchor='w', pady=(0, 8))
        self.configuration = _configuration(project)
        ttk.Label(pane, text=self.configuration).pack(anchor='w', pady=(0, 8))
        self.status = tk.StringVar(self.window, value='正在按落点散布设置联合标定，依次检查 32、64、128 个样本…')
        ttk.Label(pane, textvariable=self.status, wraplength=530, justify='left').pack(fill='x', pady=(0, 8))
        ttk.Label(pane, text='标定采用“落点散布”配置。燃时、风与静压偏差可在完整参数表中设置。样本内结果需另用独立散布复核。'
                  '应用将切换为上升定高，并更新基准门限、补偿系数和基准判定时间。',
                  wraplength=530, style='Subtitle.TLabel').pack(fill='x', pady=(0, 12))
        actions = ttk.Frame(pane)
        actions.pack(fill='x')
        self.apply_button = ttk.Button(actions, text='应用标定结果', command=self.apply,
                                       state='disabled', style='Primary.TButton')
        self.apply_button.pack(side='right')
        self.close_button = ttk.Button(actions, text='取消', command=self.close)
        self.close_button.pack(side='right', padx=8)
        from .recovery_search import calibrate_time_gain
        self.future = self.executor.submit(calibrate_time_gain, project, cancel=self.cancel.is_set,
                                           progress=self.gain_updates.put)
        self.poll_job = self.window.after(60, self.poll)

    def poll(self):
        self.poll_job = None
        if self.closed:
            return
        self.display_gain_progress()
        if not self.future.done():
            self.poll_job = self.window.after(60, self.poll)
            return
        future, self.future = self.future, None
        self.close_button.configure(text='关闭')
        try:
            row = future.result()
        except Exception as exc:
            self.status.set(f'标定未完成，未修改项目。\n{exc}')
            return
        lines = [line for line in row.get('preflight_warnings', ()) if line]
        if lines:
            lines.append('')
        lines.extend([f"基准门限 h₀    {row['trigger_m']:.10g} m",
                      f"补偿系数 k     {row['time_gain_m_s']:.10g} m/s",
                      f"基准时间 t₀    {row['time_reference_s']:.10g} s（从检测到起飞计）",
                      f"标称最高点    {row['nominal_height_m']:.3f} m"])
        from .recovery_search import gain_summary
        lines.extend(gain_summary(row))
        self.status.set('\n'.join(lines))
        self.row = row
        self.apply_button.state(['!disabled'])

    def apply(self):
        if self.closed or self.row is None:
            return
        try:
            self.apply_values(self.row, (('recovery.deploy_altitude_m', 'trigger_m'),
                                         ('recovery.time_gain_m_s', 'time_gain_m_s'),
                                         ('recovery.time_reference_s', 'time_reference_s')))
        except ProjectError as exc:
            messagebox.showerror('无法应用', str(exc), parent=self.window)


class SearchWindow(_RecoveryWindow):
    """Compare a snapshot in the background. Applying a row is always explicit."""

    def __init__(self, app, project):
        super().__init__(app)
        self.window.title('上升定高 · 目标高度反算与伞面积比较')
        self.window.geometry(f'{min(1120, self.window.winfo_screenwidth() - 64)}x560')
        self.rows = []
        self.progress = queue.SimpleQueue()
        pane = ttk.Frame(self.window, padding=14)
        pane.pack(expand=True, fill='both')
        _note(pane, '搜索按上升定高反算基准门限 h₀，按高度平均绝对误差排序。候选值用逗号分隔。'
                    '应用后请用落点散布复核。')
        self.timing = tk.StringVar(self.window)
        self._show_timing(project)
        ttk.Label(pane, textvariable=self.timing, wraplength=850).pack(fill='x', pady=(0, 6))
        form = ttk.Frame(pane)
        form.pack(fill='x')
        self.inputs = {}
        target, area = project['separation']['target_m'], project['recovery']['area_m2']
        for key, title, value in (
            ('targets', '目标最高点 / m', f'{target:g}, {target+10:g}, {target+20:g}'),
            ('areas', '首伞面积 / m²', f'{area*.8:g}, {area:g}, {area*1.2:g}'),
            ('count', '每组试验次数', '10'), ('seed', '随机种子', '42')
        ):
            var = self.inputs[key] = tk.StringVar(self.window, value=value)
            ui.form_row(form, ttk.Label(form, text=title), ttk.Entry(form, textvariable=var))
        actions = ttk.Frame(pane)
        actions.pack(fill='x', pady=10)
        self.run_button = ttk.Button(actions, text='开始比较', command=self.run, style='Primary.TButton')
        self.run_button.pack(side='left')
        self.cancel_button = ttk.Button(actions, text='取消', command=self.cancel.set, state='disabled')
        self.cancel_button.pack(side='left', padx=8)
        self.export_button = ttk.Button(actions, text='导出 CSV…', command=self.export, state='disabled')
        self.export_button.pack(side='right')
        self.apply_button = ttk.Button(actions, text='应用选中方案', command=self.apply, state='disabled')
        self.apply_button.pack(side='right', padx=8)
        self.status = tk.StringVar(self.window, value='计算完成后，选择一行可将上升定高、触发高度、目标和首伞面积写入表单。')
        ttk.Label(pane, textvariable=self.status, wraplength=850).pack(fill='x', pady=(0, 8))
        host = ttk.Frame(pane)
        host.pack(fill='both', expand=True)
        self.table = ttk.Treeview(host, columns=[c[0] for c in _COLUMNS], show='headings', selectmode='browse')
        for key, title, _ in _COLUMNS:
            self.table.heading(key, text=title)
            self.table.column(key, width=125, anchor='center')
        scrollbar = ttk.Scrollbar(host, command=self.table.yview)
        scrollbar.pack(side='right', fill='y')
        self.table.configure(yscrollcommand=scrollbar.set)
        self.table.pack(fill='both', expand=True)
        self.table.bind('<<TreeviewSelect>>', self._selection)

    def _show_timing(self, project):
        r = project['recovery']
        assisted = (f" 惯性权重 {r['inertial_weight']:g}，预测 {r['inertial_lead_s']:g} s，"
                    f"相对延迟 {r['inertial_skew_s']*1000:+g} ms。"
                    + (f" 比例范围 ±{r['accel_scale_error_pct']:g}%。" if r['accel_errors_enabled']
                       else " 加速度计误差已关闭。") if r.get('inertial_weight') else '')
        self.timing.set(f"{_configuration(project)}  ·  反算与应用均保持 k = {r['time_gain_m_s']:.10g} m/s，"
                        f"t₀ = {r['time_reference_s']:.10g} s，Cp = {r['static_pressure_cp']:.10g}。{assisted}")

    def run(self):
        if self.future is not None:
            return
        from .recovery_search import optimize
        try:
            project = self.app.get_project()
            if not project['separation']['enabled']:
                raise ProjectError('请先启用分离回收。')
            targets = _numbers(self.inputs['targets'].get(), '目标高度')
            areas = _numbers(self.inputs['areas'].get(), '首伞面积')
            count, seed = int(self.inputs['count'].get()), int(self.inputs['seed'].get())
            if count < 1 or seed < 0:
                raise ProjectError('试验次数须为正整数，随机种子须为非负整数。')
        except ValueError as exc:
            messagebox.showerror('请检查参数', str(exc), parent=self.window)
            return
        self.project = project
        self._show_timing(project)
        self.rows = []
        self.count, self.seed = count, seed
        self.table.delete(*self.table.get_children())
        for button in (self.apply_button, self.export_button, self.run_button):
            button.state(['disabled'])
        self.cancel_button.state(['!disabled'])
        self.cancel.clear()
        self.status.set(f'正在比较 {len(targets)*len(areas)} 组方案，每组 {count} 次…')
        progress = self.progress
        self.future = self.executor.submit(optimize, self.project, targets, areas, count=count, seed=seed,
                                           cancel=self.cancel.is_set, progress=lambda n, total: progress.put((n, total)))
        self.poll_job = self.window.after(80, self.poll)

    def poll(self):
        self.poll_job = None
        if self.closed:
            return
        while not self.progress.empty():
            n, total = self.progress.get_nowait()
            self.status.set(f'已计算 {n} / {total}')
        if not self.future.done():
            self.poll_job = self.window.after(80, self.poll)
            return
        future, self.future = self.future, None
        self.run_button.state(['!disabled'])
        self.cancel_button.state(['disabled'])
        if self.cancel.is_set():
            self.status.set('已取消，未修改项目。')
            return
        try:
            self.rows = future.result()
        except Exception as exc:
            self.status.set('比较未完成，未修改项目。')
            messagebox.showerror('无法比较方案', str(exc), parent=self.window)
            return
        for i, row in enumerate(self.rows):
            values = ['—' if row[k] is None else format(row[k], fmt) for k, _, fmt in _COLUMNS]
            if row['trigger_m'] is None:
                values[2] = '不可达'
            self.table.insert('', 'end', iid=str(i), values=values)
        if self.rows:
            self.table.selection_set('0')
            self.export_button.state(['!disabled'])
            self._selection()
        else:
            self.status.set('未取得可用方案，请核对无伞最高点和候选范围。')

    def _selection(self, event=None):
        selected = self.table.selection()
        if not selected:
            self.apply_button.state(['disabled'])
            return
        row = self.rows[int(selected[0])]
        if row['trigger_m'] is None:
            self.apply_button.state(['disabled'])
            self.status.set('不可达 · ' + (row.get('reason') or '未取得可用触发高度'))
        else:
            self.apply_button.state(['!disabled'])
            lines = row.get('preflight_warnings') or []
            notice = lines[0] + ' ' if lines and '需复核' in lines[0] else ''
            if row.get('nominal_height_m') is not None:
                notice += (f"标称最高点 {row['nominal_height_m']:.3f} m"
                           f"（偏差 {row['nominal_error_m']:+.3f} m），"
                           f"指令时刻 {row['nominal_trigger_time_s']:.4f} s。")
                if self.project['recovery']['sample_hz']:
                    notice += '按可达采样帧择近。'
            if row.get('over_3m_fraction') is not None:
                from .recovery_metrics import event_rate
                notice += (f" 超过 3 m {event_rate(row, 'over_3m')}，"
                           f"定时兜底 {event_rate(row, 'fallback')}。")
            self.status.set(notice + '应用会切换至上升定高，并更新门限、目标和首伞面积。')

    def apply(self):
        selection = self.table.selection()
        if not selection:
            return
        try:
            row = self.rows[int(selection[0])]
            if row['trigger_m'] is None:
                raise ProjectError('该方案未取得触发高度，无法应用。')
            self.apply_values(row, (('separation.target_m', 'target_m'), ('recovery.area_m2', 'area_m2'),
                                    ('recovery.deploy_altitude_m', 'trigger_m')))
        except ProjectError as exc:
            messagebox.showerror('无法应用方案', str(exc), parent=self.window)

    def export(self):
        path = filedialog.asksaveasfilename(parent=self.window, defaultextension='.csv',
                                             initialfile='上升定高方案比较.csv', filetypes=[('CSV', '*.csv')])
        if path:
            try:
                with open(path, 'w', encoding='utf-8-sig', newline='') as stream:
                    writer = csv.writer(stream)
                    writer.writerow([label for _, label, _ in _COLUMNS] + [
                        '标称最高点 / m', '标称偏差 / m', '标称指令时刻 / s',
                        '最高点标准差 / m', '补偿系数 k / (m/s)', '基准时间 t₀ / s', '静压误差系数 Cp',
                        '惯性权重', '速度预测时间 / s', '加速度噪声 σ / (m/s²)', '零偏 σ / (m/s²)',
                        '惯性相对延迟 / ms', '时间差 σ / ms', '启用传感器误差', '固定比例偏差 / %', '比例范围 ± / %',
                        '静态零偏 / mg', '零偏范围 ± / mg', '发射台清零', '清零帧数', '标定比例偏差 / %',
                        '标定零偏 / mg', '超过 3 m 次数', '定时兜底次数',
                        '起飞质量 / g', '开伞方式', '发射检查', '每组试验次数', '随机种子', '不可达原因'])
                    r = self.project['recovery']
                    mass = sum(_masses_g(self.project))
                    layout = RECOVERY_LAYOUTS[self.project['separation']['layout']]
                    for row in self.rows:
                        writer.writerow([row[key] for key, _, _ in _COLUMNS] + [
                            row.get('nominal_height_m'), row.get('nominal_error_m'), row.get('nominal_trigger_time_s'),
                            row.get('height_std_m'), r['time_gain_m_s'], r['time_reference_s'], r['static_pressure_cp'],
                            r['inertial_weight'], r['inertial_lead_s'], r['accel_noise_m_s2'], r['accel_bias_std_m_s2'],
                            r['inertial_skew_s']*1000, r['inertial_skew_std_s']*1000,
                            r['accel_errors_enabled'], r['accel_scale_bias_pct'], r['accel_scale_error_pct'],
                            r['accel_offset_mg'], r['accel_offset_error_mg'], r['accel_pad_zero'],
                            r['accel_pad_samples'], r['accel_cal_scale_pct'], r['accel_cal_offset_mg'],
                            row.get('over_3m_count'), row.get('fallback_count'),
                            mass, layout, ' / '.join(filter(None, row.get('preflight_warnings', ()))),
                            self.count, self.seed, row.get('reason')])
            except OSError as exc:
                messagebox.showerror('无法导出', str(exc), parent=self.window)
