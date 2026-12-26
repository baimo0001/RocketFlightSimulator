import csv
from functools import cache
import html
import json
from pathlib import Path
from .project import save_project
from .recovery_metrics import accel_description, altimeter_samples
from . import APP_NAME

EVENT_LABELS = {'ignition':'点火', 'liftoff':'起飞', 'rail_exit':'离轨', 'burnout':'燃尽',
                'recovery_threshold_confirmed':'定高确认', 'recovery_trigger_command':'首伞触发', 'separation':'分离',
                'upper_apogee':'上段最高点', 'upper_landing':'上段落地',
                'payload_apogee':'滑翔机最高点', 'payload_landing':'滑翔机落地',
                'apogee':'最高点', 'recovery_trigger':'回收计时开始', 'deployment':'首伞开伞', 'main_deployment':'主伞开伞', 'landing':'落地', 'model_limit':'模型高度上限'}
STATUS_LABELS = {'landed':'已落地', 'apogee':'已到达最高点', 'truncated':'仿真截断', 'no_liftoff':'未起飞', 'failed_ascent':'起飞失败',
                 'no_rail_exit':'未离轨', 'rail_exit':'已离轨', 'model_limit':'达到模型上限'}
STRUCTURE_LABELS = {'missing':'缺少压力输入，未计算', 'pass':'给定载荷下通过简化校核',
                    'fail':'简化校核不通过', 'not_applicable':'不满足薄壁假设，未计算'}
RECOVERY_LAYOUTS = {'side':'侧面开伞', 'top':'顶部开伞', 'split':'分离开伞'}
_TRIGGERS = {'ascent_altitude':'上升定高', 'liftoff_timer':'起飞后定时', 'fallback_timer':'定时兜底'}


def report_events(flight):
    """Merge child events for display/export; leave the primary event record intact."""
    events = flight['events']
    extra = []
    for key in ('upper', 'payload'):
        child = flight.get(key)
        if not child or child.get('release_time_s') is None or not child.get('samples'):
            continue
        for name in ('apogee', 'landing'):
            time = child.get(name + '_time_s')
            if time is None or time < child['release_time_s']:
                continue  # A shared pre-release peak already appears on the primary.
            # Child dense output explicitly includes these two solver event times.
            sample = next((s for s in child['samples'] if s['time_s'] == time), None)
            if sample is not None:
                row = {field: sample.get(field) for field in events[0]}
                row['event'] = key + '_' + name
                extra.append(row)
    return sorted(events + extra, key=lambda e: e['time_s']) if extra else events


def event_label(flight, event):
    label = EVENT_LABELS[event['event']]
    released = flight.get('upper', {}).get('release_time_s')
    if (event['event'] in ('apogee', 'landing') and released is not None
            and event['time_s'] >= released):
        return '下段' + label
    return label


def _sensor_lines(recovery, summary):
    """Distinguish a confirmed reading, output latency and actuator delay."""
    lines = []
    if recovery['mode'] == 'ascent_altitude':
        hz = recovery.get('sample_hz', 0.)
        gain = recovery.get('time_gain_m_s', 0.)
        cp = recovery.get('static_pressure_cp', 0.)
        if gain:
            lines.append(f"时间补偿 · 基准门限 {recovery['deploy_altitude_m']:.4f} m"
                         f"  ·  k = {gain:.5g} m/s  ·  t₀ = {recovery['time_reference_s']:.5g} s")
            if summary.get('recovery_elapsed_s') is not None:
                lines.append(f"检测起飞后 {summary['recovery_elapsed_s']:.4f} s"
                             f"  ·  门限修正 {summary['recovery_compensation_m']:+.3f} m"
                             f"  ·  确认时门限 {summary['recovery_threshold_m']:.3f} m")
        if recovery.get('inertial_weight'):
            lines.append(f"惯性辅助 · 权重 {recovery['inertial_weight']:g}  ·  速度预测 {recovery['inertial_lead_s']:g} s"
                         "  ·  门限比较量为融合预测值")
            lines.append(accel_description(recovery))
            if summary.get('recovery_accel_errors_enabled'):
                lines.append(f"本次比例误差 {summary['recovery_accel_scale_pct']:+.5g}%"
                             f" · 校正后 {summary['recovery_accel_effective_scale_pct']:+.5g}%"
                             f" · 静态零偏 {summary['recovery_accel_offset_mg']:+.5g} mg"
                             f" · 清零扣除量 {summary['recovery_accel_pad_correction_m_s2']:+.5g} m/s²")
            if 'recovery_inertial_skew_s' in summary:
                lines.append(f"本次惯性相对气压延迟 {summary['recovery_inertial_skew_s']*1000:+g} ms"
                             f"  ·  残余零偏 {summary['recovery_accel_bias_m_s2']:+.4g} m/s²")
        if cp:
            error = summary.get('recovery_pressure_error_m')
            lines.append(f"静压系数 Cp = {cp:g}"
                         + (f"  ·  确认瞬间静压引起的高度误差 {error:+.3f} m" if error is not None else ''))
        if hz:
            lines.append(f"定高采样 {hz:g} Hz  ·  {recovery['average_samples']:g} 点平均"
                         f"  ·  连续 {recovery['confirm_samples']:g} 帧  ·  共 {summary['recovery_sample_count']} 帧")
            if recovery['sample_noise_m']:
                lines.append(f"逐帧噪声 σ  ·  本次 {summary['recovery_sample_noise_m']:g} m"
                             f"  ·  散布 {recovery['sample_noise_m']:g} m")
        if (hz or gain or cp or recovery.get('filter_delay_s')) and summary.get('recovery_confirmation_time_s') is not None:
            reading = summary.get('recovery_filtered_height_m')
            lines.append(f"定高确认 {summary['recovery_confirmation_time_s']:.4f} s"
                         f"  ·  真高 {summary['recovery_confirmation_altitude_m']:.3f} m"
                         + (f"  ·  滤波读数 {reading:.3f} m" if reading is not None else ''))
        if recovery.get('filter_delay_s'):
            lines.append(f"额外滤波延迟 {recovery['filter_delay_s']*1000:g} ms"
                         + ('  ·  兜底先发出指令' if summary.get('recovery_trigger_reason') == 'fallback_timer' else ''))
    if recovery.get('liftoff_delay_s') and (recovery['mode'] == 'liftoff_timer' or recovery.get('fallback_s')
                                            or recovery.get('time_gain_m_s')):
        lines.append(f"计时起点 · 起飞检测延迟 {recovery['liftoff_delay_s']*1000:g} ms")
    return lines


def _recovery_lines(result):
    """Keep the command, physical opening and resulting peak distinct."""
    flight = result['flight']
    summary = flight['summary']
    config = result['project'].get('separation', {})
    lines = []

    def fmt(key, unit, values=summary):
        value = values.get(key)
        if value is not None and abs(value) < 1e-9:
            value = 0.
        return '—' if value is None else f'{value:.4g} {unit}'

    if config.get('enabled'):
        peak = fmt('peak_height_m', 'm')
        lines = [f"{RECOVERY_LAYOUTS[config['layout']]} · 箭体最高点 {peak}",
                 f"目标 {config['target_m']:g} m  ·  高度偏差 {fmt('target_error_m', 'm')}",
                 f"箭体最远漂移 {fmt('max_drift_m', 'm')}"]
        if flight.get('upper', {}).get('release_time_s') is not None:
            lines.insert(1, f"下段最高高度：{fmt('primary_apogee_m', 'm')}  ·  "
                            f"上段最高高度：{fmt('upper_apogee_m', 'm')}")
    if flight.get('sensor_samples') and result['project']['recovery']['mode'] == 'apogee':
        lines.append(f"上升段仅记录 · {len(flight['sensor_samples'])} 帧气压和模拟加速度，仍按最高点模式开伞")
    if 'recovery_trigger_reason' in summary:
        lines.extend(_sensor_lines(result['project']['recovery'], summary))
        reason = _TRIGGERS.get(summary['recovery_trigger_reason'], '未触发')
        lines.append(f"首伞指令 · {reason}  {fmt('recovery_trigger_time_s', 's')}  "
                     f"{fmt('recovery_trigger_altitude_m', 'm')}")
    if lines:
        lines.append(f"开始充伞 · {fmt('deployment_time_s', 's')}  {fmt('deployment_altitude_m', 'm')}")
    if config.get('enabled'):
        lines.append(f"伞包出舱空速 {fmt('canopy_exit_airspeed_m_s', 'm/s')}  ·  "
                     f"动压 {fmt('canopy_exit_q_pa', 'Pa')}")
        if summary.get('canopy_exit_flow_angle_deg') is not None:
            lines.append(f"出舱方向与来流夹角 {fmt('canopy_exit_flow_angle_deg', '°')}")
        lines.append(f"最大开伞载荷估算 {fmt('max_opening_load_n', 'N')}")
        for key, label in (('line', '伞绳'), ('bay', '伞舱')):
            margin = summary.get(key + '_margin_n')
            if not config[key + '_limit_n']:
                lines.append(f'{label}未提供许用载荷')
            elif margin is None:
                lines.append(f'{label}载荷余量未取得')
            else:
                lines.append(f'{label}载荷余量 {margin:.4g} N' + ('【超限】' if margin < 0 else ''))
        for key, label in (('upper', '独立上段'), ('payload', '滑翔机')):
            child = flight.get(key)
            if not child:
                continue
            status = {'landed':'已落地', 'truncated':'仿真截断', 'not_released':'未分离',
                      'model_limit':'达到模型上限'}.get(
                child['status'], child['status'])
            lines.append(f"{label} · {status}  最高点 {fmt('apogee_m', 'm', child)}")
            if child['status'] == 'landed':
                lines.append(f"落点东 {fmt('east_m', 'm', child)}  北 {fmt('north_m', 'm', child)}")
                lines.append(f"分离后留空 {fmt('airtime_s', 's', child)}  落地速度 {fmt('landing_speed_m_s', 'm/s', child)}")
    return lines + [''] if lines else []


def _recovery_plot(fig, result):
    """Plot the primary and each free body on the same time and ENU references."""
    altitude, ground = fig.subplots(1, 2)
    flight = result['flight']
    config = result['project']['separation']
    altitude.axhline(config['target_m'], color='#899aa8', linestyle=':', linewidth=1,
                     label=f"目标 {config['target_m']:g} m")
    body = '下段' if flight.get('upper', {}).get('release_time_s') is not None else '箭体'
    for trace, label, color, marker in ((flight, body, '#2479b5', 'o'),
                                        (flight.get('upper'), '上段', '#d08b26', 's'),
                                        (flight.get('payload'), '滑翔机', '#74a222', '^')):
        samples = trace.get('samples') if trace else None
        if not samples:
            continue
        altitude.plot([row['time_s'] for row in samples], [row['altitude_m'] for row in samples],
                      color=color, linewidth=1.6, label=label)
        ground.plot([row['east_m'] for row in samples], [row['north_m'] for row in samples],
                    color=color, linewidth=1.6, label=label, markevery=[-1],
                    marker=marker if trace['status'] == 'landed' else None, markersize=6)
    if frames := flight.get('sensor_samples'):
        points = frames[::max(1, len(frames)//400)]
        altitude.plot([row['time_s'] for row in points], [row['filtered_m'] for row in points],
                      '.', markersize=2.5, color='#8a539e',
                      label='融合预测量' if 'barometric_m' in frames[0] else '定高读数')
        r = result['project']['recovery']
        if r['mode'] == 'ascent_altitude' and r.get('time_gain_m_s'):
            armed = [row for row in points if row['armed']]
            if armed:
                altitude.plot([row['time_s'] for row in armed], [row['threshold_m'] for row in armed],
                              '--', linewidth=1.4, color='#b26217', label='补偿门限')
    for event in flight['events']:
        if event['event'] in ('recovery_trigger_command', 'deployment'):
            altitude.plot(event['time_s'], event['altitude_m'], 'o', markersize=4,
                          color='#c44444' if event['event']=='deployment' else '#899aa8',
                          label=EVENT_LABELS[event['event']])
    summary = flight['summary']
    if summary.get('apogee_time_s') is not None:
        altitude.plot(summary['apogee_time_s'], summary['apogee_m'], 'D', color='#243c51',
                      markerfacecolor='white', markersize=5, zorder=5,
                      label=f"最高点 {summary['apogee_m']:.2f} m")
    ground.plot(0, 0, '+', color='#243c51', markersize=10, label='发射点')
    # Nearly axial paths can have only floating-point noise on the other
    # coordinate. Equal data limits preserve the map even for a vertical flight.
    east, north, width, height = ground.dataLim.bounds
    half = max(1., .6*max(width, height))
    ground.set_xlim(east + width/2 - half, east + width/2 + half)
    ground.set_ylim(north + height/2 - half, north + height/2 + half)
    ground.set(xlabel='向东 / m', ylabel='向北 / m', aspect='equal')
    altitude.set(xlabel='相对点火时间 / s', ylabel='相对高度 / m')
    for axis in (altitude, ground):
        axis.grid(alpha=.2)
        axis.legend(fontsize=9, loc='best')


@cache
def _figure_class():
    from matplotlib import rcParams
    from matplotlib.figure import Figure

    from .plot_fonts import add_local_fonts
    add_local_fonts()
    rcParams['font.sans-serif'] = ['PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei UI',
                                 'Microsoft YaHei', 'SimHei', 'Heiti SC', 'Noto Sans CJK SC',
                                 'Arial Unicode MS', 'DejaVu Sans', 'Songti SC']
    rcParams['font.family'] = ['sans-serif','DejaVu Sans']
    rcParams['font.size'] = 11
    rcParams['axes.labelsize'] = 11
    rcParams['xtick.labelsize'] = rcParams['ytick.labelsize'] = 10
    rcParams['legend.fontsize'] = 10
    rcParams['axes.unicode_minus'] = False
    return Figure


def _sensor_plot(fig, result):
    """Keep the last frame, even when decimating a high-rate trace for display."""
    rows = result['flight']['sensor_samples']
    rows = rows[:-1:max(1, len(rows)//2000)] + [rows[-1]]
    times = [x['time_s'] for x in rows]
    top, bottom = fig.subplots(2, 1, sharex=True, gridspec_kw={'height_ratios': [3, 2]})
    top.plot(times, [x['altitude_m'] for x in rows], color='#2479b5', label='真实高度')
    assisted = 'barometric_m' in rows[0]
    if assisted:
        top.plot(times, [x['barometric_m'] for x in rows], color='#8a539e', alpha=.75, label='原始气压高度')
    top.plot(times, [x['filtered_m'] for x in rows], color='#087f8c', ls='--',
             label='融合预测量' if assisted else '滤波读数')
    top.set_ylabel('相对高度 / m')
    if result['project']['recovery']['mode'] == 'apogee':
        top.set_title('最高点模式 · 仅记录上升段')
        bottom.plot(times, [x['vertical_acceleration_m_s2'] for x in rows], label='垂向加速度')
        bottom.plot(times, [x['axial_specific_force_m_s2'] for x in rows], label='箭轴比力')
        bottom.set_ylabel('加速度 / (m/s²)')
    else:
        top.set_title('上升定高 · 实际判定使用的采样帧')
        top.plot(times, [x['threshold_m'] if x['armed'] else None for x in rows],
                 color='#b26217', label='解锁后门限')
        bottom.plot(times, [x['compensation_m'] if x['armed'] else None for x in rows],
                    color='#b26217', label='时间补偿量')
        bottom.plot(times, [x['pressure_error_m'] for x in rows], color='#8a539e', label='静压高度误差')
        key = 'inertial_height_m' if assisted else 'filtered_m'
        bottom.plot(times, [None if x[key] is None else x[key]-x['altitude_m']
                            for x in rows], color='#087f8c', label='惯性积分高度减真高' if assisted else '滤波读数减真高')
        bottom.set_ylabel('高度差 / m')
    bottom.axhline(0., color='#899aa8', ls=':', lw=.8)
    bottom.set_xlabel('点火后时间 / s')
    for ax in (top, bottom):
        ax.grid(alpha=.18)
        ax.legend(loc='best', frameon=False, ncol=2)


def make_figure(result, kind='flight'):
    if kind == 'wind_scan':
        from .wind_scan import make_scan_figure
        return make_scan_figure(result)
    if kind == 'ork_compare':
        from .ork_compare import make_comparison_figure
        return make_comparison_figure(result)
    if kind.startswith('dispersion_'):
        from .dispersion_report import make_figure as make_dispersion_figure
        return make_dispersion_figure(result, kind)
    Figure = _figure_class()
    fig = Figure(figsize=(10, 6), dpi=100, facecolor='#ffffff', layout='constrained')
    color = '#087f8c'
    flight = result['flight']
    samples = flight['samples']
    t = [x['time_s'] for x in samples]
    if kind == 'sensor' and flight.get('sensor_samples'):
        _sensor_plot(fig, result)
    elif kind == 'separation':
        _recovery_plot(fig, result)
    elif kind == 'calibration':
        calibration=result.get('calibration')
        if not calibration:
            ax=fig.subplots();ax.axis('off');ax.text(.5,.5,'导入高度计记录并完成实飞标定后显示对比',ha='center',va='center')
            return fig
        import numpy as np
        measured=calibration['record']['samples']
        samples=altimeter_samples(flight)
        t=[s['time_s'] for s in samples]
        mt=[s['time_s'] for s in measured]
        mh=[s['altitude_m'] for s in measured]
        predicted=np.interp(mt,t,[s['altitude_m'] for s in samples],left=np.nan,right=np.nan)
        ax,residual=fig.subplots(2,1,sharex=True,gridspec_kw={'height_ratios':[3,1]})
        raw=np.array([s.get('raw_altitude_m',s['altitude_m']) for s in measured])
        ax.plot(mt,raw,color='#899aa8',alpha=.5,label='高度计原始记录',linewidth=.8)
        ax.plot(mt,mh,color='#d08b26',label='高度计中值滤波',linewidth=1.4,linestyle='--')
        ax.plot(t,[s['altitude_m'] for s in samples],color=color,label='仿真',linewidth=1.6)
        ax.set(ylabel='相对发射点高度 / m');ax.legend(fontsize=10);ax.grid(alpha=.2)
        # A rejected pressure spike must not flatten the useful comparison.
        visible=np.r_[mh,predicted]
        visible=visible[np.isfinite(visible)]
        if len(visible):
            lower,upper=float(visible.min()),float(visible.max())
            margin=max(1.,.06*(upper-lower))
            ax.set_ylim(lower-margin,upper+margin)
            clipped=np.count_nonzero((raw<lower-margin)|(raw>upper+margin))
            if clipped:
                ax.text(.02,.97,f'{clipped} 个原始尖峰超出纵轴范围，CSV保留完整记录',
                        va='top',transform=ax.transAxes,fontsize=10,color='#677684')
        residual.plot(mt,predicted-np.array(mh),color=color,linewidth=1)
        residual.axhline(0,color='#899aa8',linewidth=.8)
        residual.axvline(result['motor']['burnout_time_s'],color='#d08b26',linestyle='--',label='燃尽')
        residual.set(xlabel='相对点火时间 / s',ylabel='仿真-实测 / m');residual.grid(alpha=.2)
        ax.set_xlim(min(0,min(mt)),max(mt))
        fig.suptitle(f"k = {calibration['fitted_k']:.5g}，仅拟合阻力倍率；最高点吻合不等于独立验证",fontsize=11)
    elif kind == 'aerodynamics':
        from .aerodynamics import aerodynamic_curve
        rows=aerodynamic_curve(result['project'])
        powered=aerodynamic_curve(result['project'],powered=True)
        mach=[row['mach'] for row in rows]
        ax,stack=fig.subplots(2,1,sharex=True)
        ax.plot(mach,[r['cd_model'] for r in rows],label='模型 Cd，滑行',color='#899aa8')
        ax.plot(mach,[r['cd_effective'] for r in rows],label='有效 Cd = k × 模型',color=color)
        ax.plot(mach,[r['cd_effective'] for r in powered],label='有效 Cd，发动机工作',linestyle='--',color='#d08b26')
        ax.set(ylabel='Cd（箭体迎风面积）');ax.grid(alpha=.2);ax.legend(fontsize=10)
        components=[('constant','常数 Cd'),('body_friction','箭身摩擦'),('fin_friction','尾翼摩擦'),
                    ('nose_pressure','头锥低速压差'),('nose_wave','头锥跨声速/波阻'),('transition_pressure','收缩段压差'),
                    ('fin_leading','尾翼前缘'),('fin_trailing','尾翼后缘'),('base','底阻'),('launch_lug','导轨凸起')]
        active=[(key,label) for key,label in components if any(row[key] for row in rows)]
        stack.stackplot(mach,*[[row[key] for row in rows] for key,_ in active],labels=[label for _,label in active],alpha=.8)
        stack.set(xlabel='马赫数（发射点大气，零迎角）',ylabel='有效 Cd 分量');stack.legend(fontsize=10,ncol=3,loc='upper left');stack.grid(alpha=.15)
        fig.suptitle('干涉项按 Niskanen 零迎角近似忽略；图线不代表姿态与跨声速稳定性验证',fontsize=10)
    elif kind == 'flight_combined':
        ax=fig.subplots();right=ax.twinx()
        line1=ax.plot(t,[x['altitude_m'] for x in samples],color='#2479b5',label='高度 / m',linewidth=1.8)
        line2=right.plot(t,[x['velocity_m_s'] for x in samples],color='#74a222',label='竖直速度 / m/s',linewidth=1.5)
        ax.set(xlabel='时间 / s',ylabel='高度 / m');right.set_ylabel('竖直速度 / m/s')
        ax.grid(alpha=.25,linestyle='--');lines=line1+line2
        ax.legend(lines,[x.get_label() for x in lines],loc='upper right',fontsize=10)
        for event in flight['events']:
            if event['event'] in ['burnout','apogee','deployment','landing']:
                ax.plot(event['time_s'],event['altitude_m'],'o',markersize=4,color='#b8802c')
                ax.axvline(event['time_s'],alpha=.18,color='#b8802c',linestyle='--')
    elif kind == 'flight':
        fields = [('altitude_m','高度 / m'), ('velocity_m_s','速度 / m/s'),
                  ('acceleration_m_s2','加速度 / m/s²'), ('dynamic_pressure_pa','动压 / Pa')]
        for ax, (key, label) in zip(fig.subplots(2, 2).flat, fields):
            ax.plot(t, [x[key] for x in samples], color=color, linewidth=1.6)
            ax.set(xlabel='时间 / s', ylabel=label)
            ax.grid(alpha=.18)
            for e in flight['events']:
                if e['event'] in ['apogee', 'deployment']:
                    ax.axvline(e['time_s'], color='#d08b26', alpha=.4, linestyle='--')
    elif kind == 'motor':
        m = result['motor']
        for ax, (key, label) in zip(fig.subplots(2, 2).flat,
                [('thrust_n','推力 / N'), ('remaining_propellant_kg','剩余推进剂 / kg'),
                 ('pressure_pa','燃烧室绝对压力 / Pa'), ('isp_s','发动机指标')]):
            if key in ['thrust_n','remaining_propellant_kg','pressure_pa'] and m[key] is not None:
                ax.plot(m['time_s'], m[key], color=color)
                ax.set(xlabel='时间 / s', ylabel=label); ax.grid(alpha=.18)
            else:
                ax.axis('off')
                text = '曲线模式未提供室压' if key == 'pressure_pa' else (
                    f"总冲：{m['total_impulse_ns']:.4g} N·s\n比冲：{m['isp_s']:.4g} s\n"
                    f"推进剂：{m['propellant_mass_kg']*1000:.4g} g\n曲线时长：{m['duration_s']:.4g} s")
                ax.text(.08, .6, text, va='center', transform=ax.transAxes, fontsize=12)
    else:
        a = result['analysis']
        d = result['project']['body']['diameter_m']
        ax1, ax2 = fig.subplots(2, 1)
        ax1.plot(t, [x['cg_m'] for x in samples], label='重心 CG', color=color)
        ax1.axhline(a['cp_m'], label='压心 CP（小迎角）', color='#d08b26', linestyle='--')
        ax1.set(ylabel='距头锥尖端 / m'); ax1.legend(); ax1.grid(alpha=.18)
        ax2.plot(t, [(a['cp_m']-x['cg_m'])/d for x in samples], color=color)
        ax2.axhline(0, color='#c44444', linestyle='--')
        ax2.set(xlabel='时间 / s', ylabel='静稳定裕度 / 箭体直径'); ax2.grid(alpha=.18)
    return fig


def summary_text(result, include_overview=True):
    a, m, f = result['analysis'], result['motor'], result['flight']
    s = f['summary']
    fmt = lambda v: '—' if v is None else f'{v:.4g}'
    lines = [f"状态：{STATUS_LABELS[f['status']]}",
             f"阻力模型：{'几何估算' if result['project']['body'].get('drag_model')=='geometry' else '常数 Cd'}；k={result['project']['body'].get('drag_scale',1.):.5g}",
             f"亚声速模型范围：{'范围内' if f['valid_subsonic'] else '超出范围'}",
             f"最高高度：{s['apogee_m']:.2f} m", f"最大速度：{s['max_speed_m_s']:.2f} m/s",
             f"最大马赫数：{s['max_mach']:.3f}", f"仿真时长：{s['flight_time_s']:.2f} s",
             f"离轨速度：{fmt(s['rail_exit_speed_m_s'])} m/s", f"落地速度：{fmt(s['landing_speed_m_s'])} m/s",
             f"开伞高度：{fmt(s['deployment_altitude_m'])} m", '',
             f"姿态模式：{f.get('attitude_mode','fixed')}；落点（东，北）：{fmt(f.get('east_m'))}，{fmt(f.get('north_m'))} m",
             f"着陆动能：{fmt(s.get('landing_energy_j'))} J；经验开伞载荷：{fmt(s.get('opening_load_estimate_n'))} N",
             f"起飞质量：{a['initial_mass_kg']*1000:.2f} g", f"燃尽质量：{a['dry_mass_kg']*1000:.2f} g",
             f"总冲：{m['total_impulse_ns']:.3f} N·s", f"比冲：{m['isp_s']:.3f} s",
             f"有效排气速度：{m['isp_s']*9.80665:.2f} N·s/kg", f"曲线时长：{m['duration_s']:.3f} s",
             f"燃尽时刻：{m['burnout_time_s']:.3f} s",
             f"有效推力时长（>5%峰值）：{m['effective_burn_time_s']:.3f} s",
             f"点火 / 燃尽重心：{a['cg_initial_m']*1000:.1f} / {a['cg_burnout_m']*1000:.1f} mm",
             f"压心：{a['cp_m']*1000:.1f} mm",
             f"点火 / 燃尽静稳定：{a['stability_initial_cal']:.2f} / {a['stability_burnout_cal']:.2f} cal", '',
             f"结构：{STRUCTURE_LABELS[a['structure']['status']]}"]
    st = a['structure']
    if st['hoop_stress_pa'] is not None:
        lines.extend([f"环向 / 轴向应力：{st['hoop_stress_pa']/1e6:.3g} / {st['axial_stress_pa']/1e6:.3g} MPa",
                      f"连接件应力：{st['bolt_stress_pa']/1e6:.3g} MPa"])
    lines.extend(['', '模型提示：']+a['notes']+result['warnings'])
    from .error_warnings import EXPERIMENTAL_NOTICE, compatibility_notice
    from .compatibility import LABELS
    lines.insert(1,EXPERIMENTAL_NOTICE)
    lines.insert(1,'物理模型 · '+LABELS.get(f.get('physics','standard'),'未知'))
    if f.get('attitude_mode')=='B':
        lines.insert(2,'B 档采用无滚转五自由度模型，未评估尾翼偏角和滚转耦合。')
    if s.get('frequency_adjacent_discontinuity'):
        lines.insert(3, '固有角频率诊断 · 邻接间断。低速攻角接近 45° 时取两侧单侧极限中的较大值。')
    std=result['project']['body'].get('drag_scale_std')
    if std is not None or result.get('calibration'):
        lines.insert(2,f'传入散布的条件 σ_k = {std:.5g}' if std and std>0 else 'σ_k 不可用，当前没有可传播的标定不确定度')
    if 'calibration' in result:
        calibration=result['calibration'];metrics=calibration['metrics']
        lines.extend(['','实飞标定（拟合结果）：',f"k：{calibration['fitted_k']:.6g}",
                      f"高度计最高点：{metrics['measured_apogee_m']:.3f} m",
                      f"最高点残差：{metrics['apogee_difference_m']:.4g} m",
                      f"最高点时间差：{metrics['apogee_time_difference_s']:.4g} s",
                      f"上升段均方根误差：{fmt(metrics['ascent_rmse_m'])} m",
                      f"记录：{calibration['record']['source_name']}，中值窗口 {calibration['record']['filter_window']}",
                      calibration['notice']])
        if 'k_std_components' in calibration:
            labels=dict(measurement='测量',apogee='峰值识别',mass_factor='质量',thrust_factor='推力',cg_shift_m='重心')
            lines.extend([f"综合 σ_k = {calibration['k_std']:.5g}，95% 区间 [{calibration['k_ci95'][0]:.5g}, {calibration['k_ci95'][1]:.5g}]",
                          'σ_k 分量表（无量纲）'])
            lines.extend(f"  {labels[k]}   {v:.5g}" for k,v in calibration['k_std_components'].items())
            lines.append(calibration['uncertainty_notice'])
    if not include_overview:
        overview_labels = ('状态：', '最高高度：', '最大速度：', '仿真时长：', '落地速度：')
        lines = [line for line in lines if not line.startswith(overview_labels)]
    if f.get('assessment'):
        from .validity import flight_lines
        lines = flight_lines(s, f['assessment'])+['']+lines
    if f.get('upper', {}).get('release_time_s') is not None:
        lines = [('下段' + line if line.startswith(('落地速度：', '仿真时长：', '着陆动能：'))
                  else line) for line in lines]
    from .preflight import priority_lines
    lines[:0] = priority_lines(f) + _recovery_lines(result)
    if notice := compatibility_notice(result['project']):
        lines.insert(0, notice)
    return '\n'.join(lines)


def export_report(result, directory):
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    save_project(result['project'], d/'project.json')
    (d/'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    events = report_events(result['flight'])
    tables = [('flight.csv', result['flight']['samples']), ('events.csv', events)]
    for key in ('upper', 'payload'):
        if samples := (result['flight'].get(key) or {}).get('samples'):
            tables.append((key + '.csv', samples))
    if frames := result['flight'].get('sensor_samples'):
        tables.append(('sensor.csv', frames))
    for filename, rows in tables:
        with open(d/filename, 'w', encoding='utf-8-sig', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]))
            writer.writeheader(); writer.writerows(rows)
    m = result['motor']
    with open(d/'motor.csv', 'w', encoding='utf-8-sig', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['time_s', 'thrust_n', 'remaining_propellant_kg', 'pressure_pa'])
        for i, t in enumerate(m['time_s']):
            writer.writerow([t, m['thrust_n'][i], m['remaining_propellant_kg'][i],
                             m['pressure_pa'][i] if m['pressure_pa'] else ''])
    from .aerodynamics import aerodynamic_curve
    aero_rows=aerodynamic_curve(result['project'])
    with open(d/'aerodynamics.csv','w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(aero_rows[0]));writer.writeheader();writer.writerows(aero_rows)
    extra_html='<h2>阻力模型与分量</h2><img src="aerodynamics.png" alt="Cd随马赫数及分量堆叠图">'
    plots = ['flight', 'motor', 'stability', 'aerodynamics']
    if result['project'].get('separation', {}).get('enabled'):
        plots.append('separation')
        separate_files = '、'.join(name for name, _ in tables[2:] if name != 'sensor.csv')
        extra_html = ('<h2>回收轨迹</h2><img src="separation.png" alt="各段高度与地面轨迹">'
                      + (f'<p>分离后的独立轨迹保存在 {separate_files}。</p>' if separate_files else '')
                      + extra_html)
    if frames:
        plots.append('sensor')
        passive = result['project']['recovery']['mode'] == 'apogee'
        note = ('最高点模式仅旁路记录上升段。垂向加速度与箭轴比力均为理想仿真值，'
                '门限列不控制开伞。' if passive else '逐帧门限按检测到起飞后的时间计算。')
        extra_html = ('<h2>上升段传感器</h2><p><a href="sensor.csv">逐帧记录</a>含时间、真高、测量值、'
                      '滑动平均、门限修正、静压误差、环境压力和测压孔压力。'
                      '平均窗口填满前，滤波读数为空。' + note + '</p><img src="sensor.png" alt="上升段传感器曲线">' + extra_html)
    if 'calibration' in result:
        import numpy as np
        measured=result['calibration']['record']['samples']
        samples=altimeter_samples(result['flight'])
        time=[s['time_s'] for s in samples];height=[s['altitude_m'] for s in samples]
        with open(d/'comparison.csv','w',encoding='utf-8-sig',newline='') as stream:
            writer=csv.writer(stream);writer.writerow(['time_s','raw_altitude_m','filtered_altitude_m','simulation_altitude_m','simulation_minus_filtered_m'])
            for row in measured:
                value=float(np.interp(row['time_s'],time,height)) if time[0] <= row['time_s'] <= time[-1] else None
                writer.writerow([row['time_s'],row.get('raw_altitude_m',row['altitude_m']),row['altitude_m'],
                                 '' if value is None else value,'' if value is None else value-row['altitude_m']])
        extra_html+='<h2>实飞与仿真</h2><img src="calibration.png" alt="高度计与仿真曲线及残差"><p>原始及滤波记录、对齐设置、k 和拟合条件保存在 result.json 与 project.json；comparison.csv 含逐点对比。</p>'
    for kind in plots + (['calibration'] if 'calibration' in result else []):
        fig = make_figure(result, kind)
        FigureCanvasAgg(fig)
        fig.savefig(d/f'{kind}.png', dpi=150)
        fig.clear()
    esc = html.escape
    rows = ''.join(f"<tr><td>{esc(event_label(result['flight'], e))}</td><td>{e['time_s']:.4f}</td>"
                   f"<td>{e['altitude_m']:.3f}</td><td>{e['velocity_m_s']:.3f}</td></tr>" for e in events)
    text = f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>{esc(result['project']['name'])} · {APP_NAME}</title>
<style>body{{font:17px/1.75 system-ui,-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;color:#193348;max-width:1100px;margin:40px auto;padding:0 24px}}
h1{{font-size:30px}}h2{{margin-top:32px}}pre{{white-space:pre-wrap;background:#f3f7f8;padding:20px;border-radius:8px}}
table{{border-collapse:collapse;width:100%}}td,th{{text-align:left;border-bottom:1px solid #ccd8df;padding:8px}}
img{{width:100%;height:auto}}small{{color:#526779}}@media print{{body{{margin:0}}h2{{break-after:avoid}}img{{break-inside:avoid}}}}</style>
<h1>{esc(result['project']['name'])}</h1><small>{APP_NAME} {esc(result['version'])} · {esc(result['created_at'])}</small>
<p>单级、东北天三维平动与箭轴姿态模型；开伞后使用点质量。不含地形、滚转、科氏力和多级，法向气动采用小迎角亚声速近似。</p>
<p>{esc(result['project']['notes'])}</p><h2>计算结果</h2><pre>{esc(summary_text(result))}</pre>
<h2>飞行事件</h2><table><tr><th>事件</th><th>时间 / s</th><th>高度 / m</th><th>速度 / m/s</th></tr>{rows}</table>
<h2>飞行曲线</h2><img src="flight.png" alt="高度速度加速度动压曲线">
<h2>发动机</h2><img src="motor.png" alt="发动机曲线">
<h2>静稳定</h2><img src="stability.png" alt="重心压心与静稳定裕度">
{extra_html}
<h2>本次输入快照</h2><p>同目录 project.json 可重新加载，flight.csv / motor.csv / events.csv 为原始输出。</p>
<pre>{esc(json.dumps(result['project'], ensure_ascii=False, indent=2))}</pre></html>'''
    target = d/'report.html'
    target.write_text(text, encoding='utf-8')
    return target
