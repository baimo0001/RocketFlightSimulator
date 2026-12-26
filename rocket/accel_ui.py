"""Accelerometer settings and explicit six-face fit preview."""
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .accel_calibration import AXES, FACES, axis_settings, read_six_faces
from .atmosphere import G0
from .project import ProjectError
from .separation_ui import _RecoveryWindow, _note


def sensor_controls(app, parent):
    wrapper = ttk.Frame(parent)
    wrapper.pack(fill='x')
    header = app._group(wrapper, '加速度计')
    app._field(header, 'recovery.accel_errors_enabled', '启用传感器误差', boolean=True)
    app.accel_switch = app.fields['recovery.accel_errors_enabled'][-1]
    _note(wrapper, '只影响加速度计。关闭时使用理想垂向加速度，保留已填参数。气压误差和通道时差单独设置。')
    panel = app.accel_panel = ttk.Frame(wrapper)
    raw = app._group(panel, '器件误差 · 按所用传感器填写')
    for key, text in (
        ('accel_scale_bias_pct', '固定比例偏差 / %'),
        ('accel_scale_error_pct', '比例均匀范围 ± / %'),
        ('accel_offset_mg', '静态零偏 / mg'),
        ('accel_offset_error_mg', '零偏均匀范围 ± / mg'),
        ('accel_noise_m_s2', '逐帧噪声 σ / (m/s²)'),
        ('accel_bias_std_m_s2', '残余零偏 σ / (m/s²)'),
    ):
        app._field(raw, 'recovery.'+key, text)
    _note(panel, '固定值用于单次仿真。散布在固定值两侧均匀抽样，每次飞行保持不变。±3% 填 3，1 mg = 0.001 g。')
    group = app._group(panel, '静态校正')
    app._field(group, 'recovery.accel_pad_zero', '发射台清零', boolean=True)
    app._field(group, 'recovery.accel_pad_samples', '清零平均帧数（0 取理想均值）')
    app._field(group, 'recovery.accel_cal_scale_pct', '标定比例偏差 / %')
    app._field(group, 'recovery.accel_cal_offset_mg', '标定零偏 / mg')
    app.accel_fit_button = ttk.Button(panel, text='导入六面标定 CSV…',
                                      command=lambda: app._guard(lambda: open_six_faces(app)))
    app.accel_fit_button.pack(anchor='w', pady=(0, 6))
    _note(panel, '先做比例与零偏校正，再扣除发射台静态读数。清零不消除比例误差或后续残余零偏。修改后请重新联合标定。')

    def update(*_):
        enabled = app.variables['recovery.accel_errors_enabled'].get()
        if enabled:
            panel.pack(fill='x')
        else:
            panel.pack_forget()
        zero = app.variables['recovery.accel_pad_zero'].get()
        app.fields['recovery.accel_pad_samples'][-1].state(['!disabled' if zero else 'disabled'])

    for key in ('accel_errors_enabled', 'accel_pad_zero'):
        app.variables['recovery.'+key].trace_add('write', update)
    update()


def open_six_faces(app):
    for w in app.analysis_windows:
        if isinstance(w, SixFaceWindow) and not w.closed:
            w.window.lift()
            return w
    window = SixFaceWindow(app, app.get_project())
    app.analysis_windows.append(window)
    return window


class SixFaceWindow(_RecoveryWindow):
    def __init__(self, app, project):
        super().__init__(app)
        self.project = project
        self.result = None
        self.window.title('加速度计六面标定')
        self.window.resizable(True, False)
        panel = ttk.Frame(self.window, padding=16)
        panel.pack(fill='both', expand=True)
        top = ttk.Frame(panel)
        top.pack(fill='x', pady=(0, 8))
        self.browse_button = ttk.Button(top, text='选择六面 CSV…', command=self.browse)
        self.browse_button.pack(side='left')
        self.gravity = tk.StringVar(self.window, str(G0))
        ttk.Label(top, text='参考重力 / (m/s²)').pack(side='left', padx=(16, 4))
        ttk.Entry(top, textvariable=self.gravity, width=10).pack(side='left')
        self.axis = tk.StringVar(self.window, '+Z')
        ttk.Label(top, text='向上轴').pack(side='left', padx=(16, 4))
        ttk.Combobox(top, values=FACES, state='readonly', width=5, textvariable=self.axis).pack(side='left')
        ttk.Label(panel, text='CSV 列为 face, ax_g, ay_g, az_g。朝向填 +X、-X、+Y、-Y、+Z、-Z，每面可有多帧。\n'
                              '按实际安装方向选轴。姿态和单位须已核对，参考重力变化后需重新载入。', wraplength=545).pack(anchor='w')
        self.table = ttk.Treeview(panel, columns=('axis', 'scale', 'offset', 'cross'), height=3, show='headings')
        for key, title, width in [('axis','轴',50), ('scale','比例偏差 / %',135),
                                  ('offset','零偏 / mg',130), ('cross','横向残差 RMS / mg',165)]:
            self.table.heading(key, text=title)
            self.table.column(key, width=width, anchor='center')
        self.table.pack(fill='x', pady=(12, 6))
        self.status = tk.StringVar(self.window, '导入后先预览。只更新所选轴的固定值与校正值，保留现有散布范围。')
        ttk.Label(panel, textvariable=self.status, wraplength=525).pack(anchor='w', pady=(4, 10))
        row = ttk.Frame(panel)
        row.pack(fill='x')
        self.raw_button = ttk.Button(row, text='模拟未校正器件', command=lambda: self.apply(False), state='disabled')
        self.raw_button.pack(side='left')
        self.apply_button = ttk.Button(row, text='模拟六面校正后', command=lambda: self.apply(True),
                                       state='disabled', style='Primary.TButton')
        self.apply_button.pack(side='left', padx=8)
        ttk.Button(row, text='关闭', command=self.close).pack(side='right')
        self.gravity.trace_add('write', self.invalidate)
        self.window.bind('<Escape>', lambda e: self.close())

    def invalidate(self, *_):
        self.result = None
        self.table.delete(*self.table.get_children())
        for button in (self.raw_button, self.apply_button):
            button.state(['disabled'])
        self.status.set('请按当前参考重力重新载入六面 CSV。')

    def browse(self):
        path = filedialog.askopenfilename(parent=self.window, title='选择六面加速度数据',
                                         filetypes=[('六面记录', '*.csv *.tsv *.txt'), ('所有文件', '*')])
        if path:
            self.load_path(path)

    def load_path(self, path):
        if self.future is not None or self.closed:
            return
        self.invalidate()
        try:
            gravity = float(self.gravity.get())
        except ValueError:
            self.status.set('请核对参考重力。')
            return
        self.status.set('正在检查六面记录…')
        self.browse_button.state(['disabled'])
        self.future = self.executor.submit(read_six_faces, path, gravity)
        self.poll_job = self.window.after(40, self._poll)

    def _poll(self):
        self.poll_job = None
        if self.closed:
            return
        if not self.future.done():
            self.poll_job = self.window.after(40, self._poll)
            return
        future, self.future = self.future, None
        self.browse_button.state(['!disabled'])
        try:
            result = future.result()
            if result['reference_m_s2'] != float(self.gravity.get()):
                raise ProjectError('参考重力已变化，请重新载入。')
        except (ValueError, OSError) as exc:
            self.status.set('导入失败，'+str(exc))
            return
        self.result = result
        for axis in AXES:
            fit = result['axes'][axis]
            self.table.insert('', 'end', values=(axis, f"{fit['scale_pct']:+.5f}", f"{fit['offset_mg']:+.4f}",
                                                  f"{fit['transverse_rms_mg']:.4f}"))
        for button in (self.raw_button, self.apply_button):
            button.state(['!disabled'])
        self.status.set(f"共 {sum(result['samples'].values())} 帧。已校正选项会写入同一组固定值和标定值。"
                        '不会自动估计剩余散布，需使用独立数据核对。')

    def apply(self, corrected):
        if not self.result or self.closed:
            return
        try:
            self.current_project()
            values = axis_settings(self.result, self.axis.get(), corrected=corrected)
        except ProjectError as exc:
            messagebox.showerror('无法应用六面标定', str(exc), parent=self.window)
            return
        for k, v in values.items():
            self.app.variables['recovery.'+k].set(f'{v:.10g}')
        self.close()
