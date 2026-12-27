"""Plot and export Monte Carlo results without a GUI or mandatory network access."""

import csv
import hashlib
import html
import json
from math import asin, atan2, cos, degrees, hypot, log10, radians, sin, tau
from pathlib import Path
from .error_warnings import EXPERIMENTAL_NOTICE, compatibility_notice
from . import APP_NAME
import re
from xml.etree import ElementTree

import numpy as np

from .dispersion_stats import valid_landings, numerical_landings, section_point, display_summary
from .report import _figure_class
from .recovery_metrics import event_rate, sampling_description
from .notice_rates import channels, table_rows, csv_rows, from_landings, wind_message


PLOT_TITLES = {
    "dispersion_scatter": "落点散布",
    "dispersion_deployment": "开伞高度分布",
    "dispersion_sensitivity": "输入参数与落点的秩相关",
}
MODEL_NOTE = (
    "采用共享的 ENU 三维平动与箭轴姿态内核，包含风廓线、OU 阵风与渐进双伞回收。"
    "可选六自由度、局部地形和串联动力级。未模拟科氏力。"
)
STATISTICS_NOTE = (
    "有效统计仅包含已落地且未触发本次场地档案有效性规则的样本；同时检查正静裕度和大气范围。"
    "发射条件筛查提示另行计数；数值落地不等于模型有效。"
    "有效样本椭圆是筛选后的条件统计，排除越界点可能缩小范围；同时报告全部数值落点的范围和椭圆。"
    "默认椭圆使用拆分保形法估计 95% 预测区域。固定样本数且样本可交换时有边际覆盖保证，自动停止时不作保证。样本不足或退化时仅描述本次样本。不能用作实际安全边界。失败、未落地或未完成试验没有可统计的落点。"
    "风险区为用户指定的圆。单段按落点计数，联合命中按试验计数。"
    "Spearman 秩相关量化关联程度，无法据此确定因果关系或方差贡献。"
)
_GEOGRAPHIC_NOTE = (
    "以发射点为起点，用 atan2(东偏移, 北偏移) 作为方位角、水平距离除以球半径 "
    "6,371,008.8 m 作为圆心角，计算球面正算经纬度。"
    "坐标以经度、纬度顺序记录，供局部地理参考。"
)
_STYLES = """
body{font:16px/1.6 system-ui,sans-serif;color:#193348;max-width:1000px;margin:32px auto;padding:0 20px}
h1{line-height:1.2}h2{margin-top:30px}img{width:100%;height:auto}
table{border-collapse:collapse;width:100%}td,th{padding:6px 10px;border-bottom:1px solid #ccd8df;text-align:left}
pre{overflow:auto;background:#f3f7f8;padding:16px}a{color:#087f8c}
.selection{border:2px solid #a66100;background:#fff6e5;padding:16px;font-size:18px;font-weight:600}
@media print{img{break-inside:avoid}}
"""
_INPUT_COLUMNS = (
    "wind_speed_m_s", "wind_direction_deg", "wind_east_m_s", "wind_north_m_s",
    "thrust_factor", "mass_factor", "density_factor", "tilt_east_deg", "tilt_north_deg",
    'wind_shear_exponent','gust_sigma_m_s','gust_seed','aero_damping','temperature_offset_k','cg_shift_m',
    'cd_factor','deployment_delay_offset_s','parachute_factor','thrust_tilt_east_deg','thrust_tilt_north_deg',
)
_TRIAL_COLUMNS = (
    "index", "valid", "status", "east_m", "north_m", "apogee_m",
    "deployment_altitude_m", "flight_time_s", "max_mach", "error",
    'rail_exit_speed_m_s','landing_speed_m_s','landing_energy_j','opening_load_estimate_n',
    'main_deployment_altitude_m','max_alpha_deg','max_alpha_time_s','max_alpha_dynamic_pressure_pa','max_rotation_step_period_fraction',
    'rail_exit_alpha_deg','rail_exit_wind_speed_m_s','rail_exit_wind_speed_ratio','minimum_static_margin_cal',
    'rail_exit_static_margin_cal','max_alpha_all_deg','max_dynamic_pressure_pa',
    'launch_thrust_weight_ratio','liftoff_thrust_weight_ratio',
    'deployment_speed_m_s','deployment_airspeed_m_s','deployment_flight_path_angle_deg',
    'main_deployment_speed_m_s','main_deployment_airspeed_m_s','main_deployment_flight_path_angle_deg',
    'deployment_apogee_offset_s',
    'alpha_over_5_duration_s','lateral_impulse_proxy_pa_s',
    'alpha_over_10_duration_s','alpha_over_20_duration_s','negative_margin_exposure_cal_pa_s',
    'free_minimum_static_margin_cal','max_q_static_margin_cal','burnout_static_margin_cal',
    'error_risk','calibration_state','model_sensitivity','profile_height_pct','profile_distance_m',
    'profile_limit_m','damping_height_pct','damping_distance_m','damping_limit_m',
    'near_ground_height_pct','near_ground_distance_m','near_ground_limit_m',
    'alpha_over_5_all_duration_s','lateral_impulse_proxy_all_pa_s',
    'model_flags','launch_flags','scope_flags','error_flags',
    'calc_path','solver_id','period_caps','period_retries','state_dependent','fixed_fallback',
    'friction_nodes','frequency_adjacent_discontinuity',
    'grid_check_status','grid_check_reason','grid_check_horizontal_mm','grid_check_apogee_mm','grid_check_event_ms',
    'reference_check_status','reference_check_reason','reference_check_horizontal_mm','reference_check_apogee_mm','reference_check_event_ms',
)
_COLOR = "#087f8c"
_ACCENT = "#b27626"
_STAGE_COLORS = ('#4267ac', '#93499b', '#228a55', '#b84170', '#477988', '#98532e',
                 '#6560cc', '#1a738a', '#b76c89', '#62702b', '#994a59', '#5d5373')
_EARTH_RADIUS_M = 6_371_008.8
_FORMULA_PREFIX = re.compile(r"^[\s\ufeff]*[=+\-@＝＋－＠]")
_XML_INVALID = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _children(summary):
    for key, part in summary.get('section_landings', {}).get('parts', {}).items():
        if key == 'primary':
            continue
        if key == 'upper':
            marker, color = 's', '#c57828'
        elif key == 'payload':
            marker, color = '^', '#719c23'
        else:
            index = int(key.split('_')[1])-1
            marker = 'DvpPXh'[index % 6]
            color = _STAGE_COLORS[index % len(_STAGE_COLORS)]
        yield key, part, marker, color


def _radial(ax, contour, unit):
    if not contour:
        return
    rows = contour['sectors']
    if not any(r['radius_m'] is not None for r in rows):
        return
    center = np.array(contour['center_m'])/unit
    rows = [*rows, rows[0]]
    a = np.radians([r['angle_deg'] for r in rows])
    directions = np.column_stack((np.cos(a),np.sin(a)))
    def path(name):
        radius = np.asarray([r[name] for r in rows],float)
        return center + directions*radius[:,None]/unit
    xy = path('radius_m')
    ax.plot(*xy.T,color='#39806c',lw=1.25,marker='.',label='分方向径向 P95（描述）')
    if contour['bootstrap_draws']:
        low, high = path('low_m'), path('high_m')
        for i in range(len(rows)-1):
            band = np.array([low[i],low[i+1],high[i+1],high[i]])
            if np.isfinite(band).all():
                ax.fill(*band.T,alpha=.16,color='#39806c')


def _scatter(ax, result, landed):
    from matplotlib.patches import Circle, Ellipse

    summary = display_summary(result)
    extent = max((abs(zone[key]) for zone in summary["risks"]
                  for key in ("east_m", "north_m", "radius_m")), default=0.0)
    # Keep extremely large but finite dimensions representable in Matplotlib.
    axis_unit = 10.0 ** int(log10(extent)) if extent > 1e100 else 1.0
    unit_label = "m" if axis_unit == 1.0 else f"{axis_unit:.0e} m"
    sections = summary.get('section_landings')
    primary = '主段 · ' if sections else ''
    if landed:
        for state,color,label in [('low',_COLOR,'低敏感度'),('high','#c1660a','高敏感度'),('unassessed','#6e7685','未评估')]:
            subset=[r for r in landed if (r.get('assessment') or {}).get('error_risk','unassessed')==state]
            if subset:
                ax.scatter([row["east_m"]/axis_unit for row in subset],[row["north_m"]/axis_unit for row in subset],
                           s=15,alpha=.68,color=color,label=primary+f'{label}（{len(subset)}）')
        extrapolated=[r for r in landed if (r.get('assessment') or {}).get('calibration_state')=='outside']
        if extrapolated:
            ax.scatter([r['east_m']/axis_unit for r in extrapolated],[r['north_m']/axis_unit for r in extrapolated],
                       s=34,facecolors='none',edgecolors='#7d4292',label='超出标定范围')
    elif not sections or not sections['joint']['count']:
        _empty(ax, "没有有效落点")
    diagnostic=[r for r in numerical_landings(result['trials']) if not r['valid']]
    if diagnostic:
        ax.scatter([r['east_m']/axis_unit for r in diagnostic],[r['north_m']/axis_unit for r in diagnostic],
                   marker='x',s=22,color='#b53333',label=primary+f'模型越界诊断落点（{len(diagnostic)}）')
    ellipses = [(summary['all_landings']['ellipse'], '#b53333', '--', primary+'全部数值落点'),
                (summary['low_risk']['ellipse'], _COLOR, '-', primary+'低敏感度子集')]
    for key, part, marker, color in _children(summary):
        children = [xy for r in result['trials'] if (xy := section_point(r, key)) is not None]
        if children:
            ax.scatter(*(np.asarray(children).T / axis_unit), marker=marker, s=18, alpha=.65,
                       color=color, label=f"{part['label']}（{len(children)}）及同色椭圆")
            ellipses.append((part['ellipse'], color, '-', None))
    ax.scatter(0, 0, marker="^", s=55, zorder=4, color="#243c51", label="发射点")
    for ellipse, color, style, name in ellipses:
        if not ellipse:
            continue
        east, north, major, minor = (ellipse[key] / axis_unit for key in
                                     ("center_east_m", "center_north_m", "semi_major_m", "semi_minor_m"))
        label = None if not name else f"{name} {'95% 预测估计' if ellipse.get('predictive') else '描述椭圆'}（样本内 {ellipse['coverage']:.1%}）"
        if ellipse["rank"] == 2:
            ax.add_patch(Ellipse((east, north), 2 * major, 2 * minor, angle=ellipse["angle_deg"],
                                 facecolor="none", edgecolor=color, linestyle=style, linewidth=1.6, label=label))
        elif ellipse["rank"] == 1:
            angle = radians(ellipse["angle_deg"])
            dx, dy = major * cos(angle), major * sin(angle)
            ax.plot([east - dx, east + dx], [north - dy, north + dy], color=color, linestyle=style, label=label)
        else:
            ax.scatter(east, north, s=110, facecolors="none", edgecolors=color, label=label)
    _radial(ax,summary.get('radial_contour'),axis_unit)
    bounds=(sections['joint'] if sections else summary['all_landings'])['bounds']
    if bounds:
        ax.plot([bounds[k]/axis_unit for k in ('east_min_m','east_max_m','east_max_m','east_min_m','east_min_m')],
                [bounds[k]/axis_unit for k in ('north_min_m','north_min_m','north_max_m','north_max_m','north_min_m')],
                color='#636b76',linestyle=':',label='各段联合范围（已知落点）' if sections else '全部数值落点范围（100%）')
    selection=summary['selection']
    title = '各段落点散布与联合范围' if sections else '落点散布'
    ax.set_title(title+'\n'+primary+'有效比例 '+_display(selection['valid_fraction_completed'],'.1%')+
                 f"（{len(landed)}/{summary['counts']['completed']} 次已完成）")
    for i, zone in enumerate(summary["risks"]):
        center = (zone["east_m"] / axis_unit, zone["north_m"] / axis_unit)
        ax.add_patch(Circle(center, zone["radius_m"] / axis_unit, facecolor="#c65252",
                            alpha=0.35, edgecolor="#a22b2b", label=zone["name"] if len(summary["risks"]) <= 6
                            else ('用户风险区' if not i else None)))
    ax.set(xlabel=f"东向距离 / {unit_label}", ylabel=f"北向距离 / {unit_label}", aspect="equal")
    ax.autoscale_view()
    # Preserve equal scales without collapsing a calm or unidirectional
    # cloud to a single pixel when one coordinate is round-off noise.
    x0, x1 = ax.get_xlim()
    y0, y1 = ax.get_ylim()
    width, height = x1-x0, y1-y0
    if height < .55*width:
        center = (y0+y1)/2
        ax.set_ylim(center-.275*width, center+.275*width)
    elif width < .55*height:
        center = (x0+x1)/2
        ax.set_xlim(center-.275*height, center+.275*height)
    for label in ax.legend(loc="upper left", bbox_to_anchor=(1.02, 1), fontsize=8).get_texts():
        label.set_parse_math(False)
    ax.grid(alpha=0.25)


def _empty(ax, message):
    ax.text(0.5, 0.55, message, ha="center", va="center", transform=ax.transAxes)


def _deployment(ax, result, landed):
    ax.set(xlabel="开伞高度 / m", ylabel="样本数")
    values = [row["deployment_altitude_m"] for row in landed if row["deployment_altitude_m"] is not None]
    if not values:
        _empty(ax, "有效落点中没有开伞记录")
        return
    ax.hist(values, bins=min(30, int(np.ceil(np.sqrt(len(values))))), color=_COLOR, edgecolor="white")
    median = result["summary"]["deployment"]["p50_m"]
    ax.axvline(median, color=_ACCENT, linestyle="--", label=f"中位数 {median:.4g} m · 已开伞 {len(values)}")
    ax.legend()
    ax.grid(axis="y", alpha=0.25)


def _sensitivity(ax, result):
    ax.set(xlabel="Spearman ρ", xlim=(-1.05, 1.05))
    associations = result["summary"]["sensitivity"]
    outputs = ("east_rho", "north_rho", "distance_rho")
    if not any(item[key] is not None for item in associations for key in outputs):
        _empty(ax, "样本不足或参数、落点指标没有变化，无法计算秩相关")
        return

    y = np.arange(len(associations))
    for i, (key, label, color) in enumerate(zip(
        outputs, ("东向落点", "北向落点", "离发射点距离"), (_COLOR, "#467fb6", _ACCENT),
    )):
        rows = [j for j, item in enumerate(associations) if item[key] is not None]
        ax.barh(y[rows] + (i - 1) * 0.23, [associations[j][key] for j in rows],
                height=0.21, label=label, color=color)
    ax.set_yticks(y, [item["label"] for item in associations])
    ax.invert_yaxis()
    ax.axvline(0, color="#243c51", linewidth=0.75)
    ax.grid(axis="x", alpha=0.25)
    ax.legend(loc="lower right")


def make_figure(result, kind):
    """Build a backend-neutral Figure for the existing plot renderer."""
    if kind not in PLOT_TITLES:
        raise ValueError(f"未知落点散布图表：{kind}")
    Figure = _figure_class()
    fig = Figure(figsize=(9, 5.5), dpi=100, facecolor="white", layout="constrained")
    ax = fig.subplots()
    ax.set_title(PLOT_TITLES[kind])
    if kind == "dispersion_sensitivity":
        _sensitivity(ax, result)
    else:
        landed = valid_landings(result["trials"])
        if kind == "dispersion_scatter":
            _scatter(ax, result, landed)
        else:
            _deployment(ax, result, landed)
    return fig


def _display(value, format_spec=".4g"):
    return "—" if value is None else format(value, format_spec)


def _table(headers, rows):
    def cells(tag, row):
        return "<tr>" + "".join(f"<{tag}>{html.escape(str(value))}</{tag}>" for value in row) + "</tr>"

    return ("<table><thead>" + cells("th", headers) + "</thead><tbody>"
            + "".join(cells("td", row) for row in rows) + "</tbody></table>")


def _notice_rates(result):
    return result['summary'].get('model_notice_rates') or from_landings(numerical_landings(result['trials']))


def _notices_html(result):
    rates=_notice_rates(result)
    labels=channels(rates)
    if not any(rates[0][k]['assessed'] for k in labels):
        return '<p>模型敏感度出现率未评估。需开启逐次比较并取得完整的配对结果。</p>'
    return ('<h3>按离轨攻角分组的模型敏感度提示</h3>'
            '<p>单元格为提示数 / 该项已评估数（出现率）。按主计算的离轨攻角分组，'
            '区间含下限。模式比较标准与兼容计算，阻尼比较当前模式的两种气动阻尼。'
            '任一提示每次最多计一次。未评估不计入分母。出现率不代表实飞超差概率。</p>'
            '<div style="overflow-x:auto">'+_table(('离轨攻角','数值落地',*labels.values()),
                                                  table_rows(rates))+'</div>')


def _section_html(sections):
    parts, joint = sections['parts'], sections['joint']
    rows = []
    for part in [*parts.values(), dict(joint, label='各段联合')]:
        bounds, ellipse = part['bounds'] or {}, part.get('ellipse') or {}
        rows.append((part['label'], part['count'], part.get('not_released', '—'), part.get('unknown', '—'),
                     *(_display(bounds.get(k)) for k in ('east_min_m', 'east_max_m', 'north_min_m', 'north_max_m')),
                     _display(part['max_distance_m']), _display(part.get('radius95_m')),
                     _display(ellipse.get('semi_major_m')), _display(ellipse.get('semi_minor_m')),
                     _display(ellipse.get('coverage'), '.1%')))
    output = ('<h2>各段落点与联合范围</h2>'
              f"<p>{joint['trials']} 次已完成试验中，{joint['complete_trials']} 次各段落点完整，"
              f"{joint['incomplete_trials']} 次有未知落点。已知落点共 {joint['count']} 个。</p>"
              '<p>按段独立统计，包含越界诊断点。未分离的部分随主段着地，不重复计点。'
              '联合范围取各段已知落点的坐标极值。各段椭圆不能推断一次试验中所有部分同时落入的概率。</p>'
              '<div style="overflow-x:auto">')
    output += _table(('部分', '落点数', '未分离', '未知', '东最小 / m', '东最大 / m', '北最小 / m', '北最大 / m',
                      '最远 / m', '半径 P95 / m', '半长轴 / m', '半短轴 / m', '样本内覆盖'), rows) + '</div>'
    if joint['risks']:
        output += ('<h3>联合命中</h3><p>每个区域按试验计数，多段命中只计一次。已有一段命中即可判定命中。'
                   '没有已知命中且有落点缺失时记为未知。已判定比例仅使用可判定试验。'
                   '全部已完成试验的比例范围分别假设未知全部未命中、全部命中。</p>')
        output += _table(('区域', '命中', '未命中', '未知', '已判定命中率', '全部已完成试验的比例范围'),
                         [(z['name'], z['hits'], z['misses'], z['unknown'], _display(z['fraction'], '.2%'),
                           f"{_display(z['min_fraction'], '.2%')} 至 {_display(z['max_fraction'], '.2%')}")
                          for z in joint['risks']])
        output += '<h3>分段命中</h3>' + _table(
            ('部分', '区域', '命中 / 该段已知落点', '命中率'),
            [(p['label'], z['name'], f"{z['hits']} / {z['total']}", _display(z['fraction'], '.2%'))
             for p in parts.values() for z in p['risks']])
    return output


def _summary_html(result):
    summary = display_summary(result)
    counts = summary["counts"]
    incomplete = result["requested"] - result["completed"]
    completed_title = "已取消" if result["cancelled"] else "椭圆面积已收敛，提前结束" if result.get('converged') else "计算结束"
    count_table = _table(
        ("请求", "已完成", "未完成", "有效落点", "数值失败", "未落地", "落地但超出模型适用条件"),
        [(result["requested"], result["completed"], incomplete, counts["valid_landings"],
          counts["failed"], counts["non_landed"], counts["invalid_model"])],
    )
    sections = summary.get('section_landings')
    output = f"<h2>试验状态</h2><p>{completed_title} · 随机种子 {result['config']['seed']}</p>"
    if sections:
        output += _section_html(sections) + '<h3>主段试验状态</h3>'
    output += count_table
    if sampling := sampling_description(result.get('project', {})):
        output += '<p>' + html.escape(sampling) + '</p>'
    if stats := summary.get('recovery_stats'):
        def metric(key):
            value = stats.get(key)
            return '—' if value is None else f'{value:.3f}'
        output += '<h2>分离回收</h2>' + _table(
            ('试验数', '平均最高点 / m', '最高点标准差 / m', '平均绝对误差 / m', '最远漂移均值 / m', '最大开伞载荷均值 / N', '未开伞', '定时兜底'),
            [(stats['count'], metric('mean_height_m'), metric('height_std_m'), metric('mean_error_m'), metric('mean_drift_m'),
              metric('mean_load_n'), event_rate(stats, 'miss'), event_rate(stats, 'fallback'))])
        output += (f"<p>漂移统计 {stats['drift_count']} 次，载荷统计 {stats['load_count']} 次。"
                   "分离回收的漂移和开伞载荷只统计主段与独立上段。</p>")
        if stats.get('over_3m_fraction') is not None:
            output += f"<p>最高点与目标相差超过 3 m 的比例为 {event_rate(stats, 'over_3m')}。</p>"
    if sections:
        output += '<h2>主段诊断</h2><p>以下有效性筛选、灵敏度、开伞和风险区统计仅针对主段。自动停止也只检查主段收敛。</p>'
    from .compatibility import LABELS
    model=result.get('project',{}).get('attitude',{}).get('physics','standard')
    output+='<p>物理模型 · '+LABELS.get(model,'未知')+'</p>'
    if notice := compatibility_notice(result.get('project', {})):
        output += '<p class="selection">' + html.escape(notice) + '</p>'
    for key in ('grid_check', 'reference_check'):
        if not summary.get(key):
            continue
        from .grid_check import message
        check=summary[key]
        style=' class="selection"' if check['status'] in ('warning','incomplete') else ''
        output+=f'<p{style}>'+html.escape(message(check))+'</p>'
    if summary.get('near_ground'):
        output+='<p>'+html.escape(wind_message(summary['near_ground']))+'</p>'
    if result['config'].get('sampling')=='sobol':
        output+='<p>加扰 Sobol 样本存在依赖，椭圆和风险区比例仅供描述，不使用独立抽样覆盖保证。</p>'
    contour=summary.get('radial_contour')
    if contour:
        output+='<h3>全部数值落点的分方向径向 P95</h3><p>以样本坐标中位数为中心，从正东逆时针计角。每区至少 20 点。固定次数独立抽样时，阴影为固定中心和分区的逐区 bootstrap 95% 区间。</p>'
        output+=_table(('中心角 / °','样本数','径向 P95 / m','区间下限 / m','区间上限 / m'),
                       [(r['angle_deg'],r['n'],_display(r['radius_m']),_display(r['low_m']),_display(r['high_m']))
                        for r in contour['sectors']])
    if summary.get('damping_groups'):
        output+='<p>气动阻尼的两种模型按等概率抽样。两组中心差包含抽样波动，权重未经实飞标定。</p>'
        output+=_table(('气动阻尼','落地样本','东向均值 / m','北向均值 / m'),
                       [(label,g['count'],_display(g['east_m']),_display(g['north_m']))
                        for key,label in [('linear','线性'),('reference','参考')]
                        for g in [summary['damping_groups'][key]]])
    layers=summary['layers']
    risk=layers['error_risk']
    calibration=layers['calibration']
    low=summary['low_risk']
    output+=_table(('数值落地','适用范围内','模型敏感度（低 / 高 / 未评估）','标定范围（内 / 外 / 未评估）'),
                   [(layers['numerical'],layers['in_scope'],
                     f"{risk['low']} / {risk['high']} / {risk['unassessed']}",
                     f"{calibration['inside']} / {calibration['outside']} / {calibration['unassessed']}")])
    output+='<p>模型敏感度与标定统计以全部数值落点为分母。高敏感度和标定外推仅作标注，未评估不计入低敏感度。</p>'
    if low['ellipse']:
        e=low['ellipse']
        output+=f"<p>低敏感度子集椭圆（{low['count']} 组） 半长轴 {e['semi_major_m']:.3g} m，半短轴 {e['semi_minor_m']:.3g} m，样本内覆盖 {e['coverage']:.1%}。{'拆分保形估计' if e['predictive'] else '仅作描述'}。</p>"
    else:
        output+='<p>低敏感度子集为空，无法估计该子集椭圆。</p>'
    output+=_notices_html(result)
    all_landings, selection = summary['all_landings'], summary['selection']
    output += (f"<p class='selection'>有效样本比例 {_display(selection['valid_fraction_completed'], '.1%')}"
               f"（{counts['valid_landings']}/{counts['completed']} 次已完成）；"
               f"占全部数值落点 {_display(selection['valid_fraction_landed'], '.1%')}"
               f"（{counts['valid_landings']}/{all_landings['count']}）。<br>"
               f"有效样本95%椭圆覆盖全部数值落点的比例："
               f"{_display(selection['valid_ellipse_coverage_all_landings'], '.1%')}。</p>"
               "<p>筛选可能排除漂移更大的轨迹，不能用有效样本椭圆代替全部样本范围。"
               "全部数值落点含越界诊断点，位置本身存在模型不确定性；失败和未落地试验不在范围内。</p>")
    output += '<h2>' + ('主段 · ' if sections else '') + '全部数值落点范围（含越界诊断点）</h2>'
    if bounds := all_landings['bounds']:
        output += _table(('数量','东向最小 / m','东向最大 / m','北向最小 / m','北向最大 / m','最远距离 / m','95%半径 / m'),
            [(all_landings['count'],*(_display(bounds[k]) for k in ('east_min_m','east_max_m','north_min_m','north_max_m')),
              _display(all_landings['max_distance_m']),_display(all_landings['radius95_m']))])
        full=all_landings['ellipse']
        output += (f"<p>全部数值落点95%椭圆：半长轴 {full['semi_major_m']:.4g} m，半短轴 {full['semi_minor_m']:.4g} m，"
                   f"样本内覆盖 {full['coverage']:.1%}（{'拆分保形估计' if full.get('predictive') else '仅描述'}）。100% 范围采用上表坐标极值。</p>")
    else:
        output += '<p>没有取得数值落点，不能给出范围。</p>'
    if summary.get('validity'):
        from .validity import dispersion_lines
        output += '<h2>模型有效性与发射条件</h2><pre>'+html.escape('\n'.join(dispersion_lines(summary['validity'])))+'</pre>'
    ellipse = summary["ellipse"]
    if ellipse:
        output += (
            f"<h2>有效样本落点统计（条件统计）</h2><p>质心（东，北）："
            f"（{ellipse['center_east_m']:.4g}，{ellipse['center_north_m']:.4g}）m。"
            f"最远落点：{summary['max_distance_m']:.4g} m。"
            f"离发射点的 95% 样本半径：{summary['radius95_m']:.4g} m。</p>"
            f"<p>椭圆样本内覆盖 {ellipse['coverage']:.1%}（{'拆分保形估计' if ellipse.get('predictive') else '仅描述'}）。"
            f"长半轴 {ellipse['semi_major_m']:.4g} m，短半轴 {ellipse['semi_minor_m']:.4g} m，"
            f"由正东逆时针旋转 {ellipse['angle_deg']:.4g}°。</p>"
        )
    else:
        output += "<h2>有效样本落点统计（条件统计）</h2><p>没有有效落点。</p>"
    deployment = summary["deployment"]
    output += f"<h2>开伞高度</h2><p>有效落点中未开伞 {counts['no_deployment']} 次。</p>"
    if deployment:
        output += _table(
            ("已开伞", "均值 / m", "总体标准差 / m", "P05 / m", "P50 / m", "P95 / m", "最小 / m", "最大 / m"),
            [(deployment["count"], *(_display(deployment[key]) for key in
              ("mean_m", "std_m", "p05_m", "p50_m", "p95_m", "min_m", "max_m")))],
        )
    else:
        output += "<p>没有符合统计条件的开伞记录。</p>"
    if summary["risks"]:
        columns = ["名称", "半径 / m", "命中 / 有效落点", "命中率"]
        include_interval = result['config'].get('sampling')!='sobol'
        if include_interval:
            columns.append('Wilson 95% 区间')
        frequencies = []
        for zone in summary['risks']:
            values = [zone["name"], _display(zone["radius_m"]), f"{zone['hits']} / {zone['total']}",
                      _display(zone["fraction"], ".2%")]
            if include_interval:
                values.append(f"{_display(zone['ci95_low'], '.2%')} 至 {_display(zone['ci95_high'], '.2%')}")
            frequencies.append(values)
        output += "<h2>" + ("主段 · " if sections else "") + "风险区</h2><p>各区独立计数，命中率分母为全部有效落点。</p>" + _table(columns,frequencies)
        output += '<p>全部数值落点口径（含越界诊断，仅为本次计算频率）：</p>'+_table(
            ('名称','命中 / 全部数值落点','命中率'),
            [(z['name'],f"{z['hits']} / {z['total']}",_display(z['fraction'],'.2%')) for z in all_landings['risks']])
    return output


def _report_html(result, geographic):
    project = result["project"]
    name = html.escape(project["name"])
    plots = "".join(f'<h2>{title}</h2><a href="{kind}.svg"><img src="{kind}.png" alt="{title}"></a>'
                    for kind, title in PLOT_TITLES.items())
    maps = (' · <a href="map.html">地理位置</a> · <a href="landing.geojson">GeoJSON</a>'
            ' · <a href="landing.kml">KML</a>') if geographic else ""
    if 'section_landings' in display_summary(result):
        maps = ' · <a href="sections.csv">分段与联合统计 CSV</a>' + maps
    config = html.escape(json.dumps(result["config"], indent=2, ensure_ascii=False, allow_nan=False))
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{name} · 落点散布 · {APP_NAME}</title><style>{_STYLES}</style></head><body>
<h1>{name} · 落点散布</h1><p>{'A 档落点不可靠。' if result['config'].get('attitude_mode')=='A' else ''}{EXPERIMENTAL_NOTICE}</p>
<p>{APP_NAME} 版本 {html.escape(result['version'])} · {html.escape(result['created_at'])}</p>
<p>{html.escape(project.get('notes', ''))}</p><p>{MODEL_NOTE}</p><p>{STATISTICS_NOTE}</p>
{_summary_html(result)}
{plots}
<h2>数据文件</h2><p><a href="trials.csv">逐次试验 CSV</a> · <a href="model_sensitivity_by_angle.csv">分层提示率 CSV</a> · <a href="result.json">完整结果 JSON</a>{maps}</p>
<details><summary>本次输入</summary><pre>{config}</pre></details>
</body></html>"""


def _coordinate(latitude, longitude, east_angle, north_angle):
    """Return [longitude, latitude] from tangent-plane angular offsets."""
    lat, lon = radians(latitude), radians(longitude)
    distance = hypot(east_angle, north_angle)
    bearing = atan2(east_angle, north_angle)
    lat_end = asin(max(-1.0, min(1.0, sin(lat) * cos(distance) + cos(lat) * sin(distance) * cos(bearing))))
    lon_end = lon + atan2(sin(bearing) * sin(distance) * cos(lat), cos(distance) - sin(lat) * sin(lat_end))
    return [(degrees(lon_end) + 180) % 360 - 180, degrees(lat_end)]


def _outline(east, north, major, minor, angle, segments=72):
    theta = radians(angle)
    dx, dy = cos(theta), sin(theta)
    points = []
    for i in range(segments):
        phase = tau * i / segments
        along, across = major * cos(phase), minor * sin(phase)
        points.append((east + (dx * along - dy * across), north + (dy * along + dx * across)))
    return points + points[:1]


def _split_antimeridian(points):
    segments = [[points[0]]]
    for start, end in zip(points, points[1:]):
        lon_start, lat_start = start
        lon_end, lat_end = end
        jump = lon_end - lon_start
        if abs(jump) > 180:
            edge = -180.0 if jump > 0 else 180.0
            before = edge - lon_start
            fraction = before / (before + (lon_end + edge))
            latitude = lat_start + fraction * (lat_end - lat_start)
            segments[-1].append([edge, latitude])
            segments.append([[-edge, latitude]])
        segments[-1].append(end)
    return segments


def _geographic_features(result):
    config = result["config"]
    latitude, longitude = config["latitude_deg"], config["longitude_deg"]
    features = []

    def add(name, kind, geometry, angular_offsets, **properties):
        points = [_coordinate(latitude, longitude, east, north) for east, north in angular_offsets]
        if geometry == "Point":
            points = points[0]
        else:
            segments = _split_antimeridian(points)
            if len(segments) > 1:
                geometry, points = "MultiLineString", segments
        features.append({
            "type": "Feature", "geometry": {"type": geometry, "coordinates": points},
            "properties": {"name": name, "kind": kind, **properties},
        })

    def add_point(name, kind, east, north, **properties):
        add(name, kind, "Point", [(east / _EARTH_RADIUS_M, north / _EARTH_RADIUS_M)], **properties)

    summary = display_summary(result)
    sections = summary.get('section_landings')
    primary = '主段 · ' if sections else ''
    add_point("发射点", "launch", 0, 0)
    for row in numerical_landings(result["trials"]):
        kind='landing' if row['valid'] else 'diagnostic'
        add_point(primary+f"试验 {row['index']}"+('（越界诊断）' if not row['valid'] else ''), kind,
                  row["east_m"], row["north_m"], index=row["index"],valid=row['valid'])
    ellipses = [(summary['ellipse'], 'ellipse', primary+'有效样本95%椭圆（条件统计）', {}),
                (summary['all_landings']['ellipse'], 'all_ellipse', primary+'全部数值落点95%椭圆', {}),
                (summary['low_risk']['ellipse'], 'low_risk_ellipse', primary+'低敏感度子集椭圆', {})]
    for key, part, _, color in _children(summary):
        for row in result['trials']:
            if (point := section_point(row, key)) is not None:
                add_point(f"试验 {row['index']} · {part['label']}", key, *point, index=row['index'], color=color)
        ellipses.append((part['ellipse'], key+'_ellipse', part['label']+'落点椭圆', dict(color=color)))
    for ellipse, kind, name, style in ellipses:
        if not ellipse:continue
        east, north = ellipse["center_east_m"], ellipse["center_north_m"]
        if kind=='ellipse':add_point(primary+"有效落点质心", "center", east, north)
        if ellipse["rank"]:
            outline = _outline(east / _EARTH_RADIUS_M, north / _EARTH_RADIUS_M,
                               ellipse["semi_major_m"] / _EARTH_RADIUS_M, ellipse["semi_minor_m"] / _EARTH_RADIUS_M,
                               ellipse["angle_deg"], segments=2 if ellipse["rank"] == 1 else 72)
            if ellipse["rank"] == 1:
                outline.pop()
            add(name, kind, "LineString", outline, coverage=ellipse["coverage"], **style)
        elif style:
            add_point(name+'（重合点）', kind, east, north, coverage=ellipse['coverage'], **style)
    boxes = [(summary['all_landings']['bounds'], primary+'全部数值落点范围（100%）', 'all_bounds')]
    if sections:
        boxes.append((sections['joint']['bounds'], '各段联合范围（已知落点）', 'joint_bounds'))
    for bounds, label, kind in boxes:
        if not bounds:
            continue
        outline=[(bounds[e]/_EARTH_RADIUS_M,bounds[n]/_EARTH_RADIUS_M) for e,n in (
            ('east_min_m','north_min_m'),('east_max_m','north_min_m'),('east_max_m','north_max_m'),
            ('east_min_m','north_max_m'),('east_min_m','north_min_m'))]
        add(label, kind, 'LineString',outline)
    for zone in result["summary"]["risks"]:
        east, north, radius = zone["east_m"], zone["north_m"], zone["radius_m"]
        angle = radius / _EARTH_RADIUS_M
        add(zone["name"], "risk", "LineString",
            _outline(east / _EARTH_RADIUS_M, north / _EARTH_RADIUS_M, angle, angle, 0), radius_m=radius)
    return {"type": "FeatureCollection", "features": features, "description": _GEOGRAPHIC_NOTE}


def _write_kml(result, features, target):
    root = ElementTree.Element("kml", xmlns="http://www.opengis.net/kml/2.2")
    document = ElementTree.SubElement(root, "Document")
    ElementTree.SubElement(document, "name").text = _XML_INVALID.sub("\ufffd", result["project"]["name"])
    ElementTree.SubElement(document, "description").text = _GEOGRAPHIC_NOTE

    def add_coordinates(parent, kind, coords):
        node = ElementTree.SubElement(parent, kind)
        ElementTree.SubElement(node, "coordinates").text = " ".join(f"{lon:.10f},{lat:.10f},0" for lon, lat in coords)

    colors = dict(ellipse="ff2676b2", all_ellipse="ff3333b5", all_bounds="ff766b63",
                  joint_bounds="ff513c24", low_risk_ellipse="ff8c7f08", risk="ff3030bc")
    for feature in features['features']:
        props = feature['properties']
        if color := props.get('color'):
            colors[props['kind']] = 'ff' + color[5:7] + color[3:5] + color[1:3]
    for kind, color in colors.items():
        style = ElementTree.SubElement(document, "Style", id=kind)
        line = ElementTree.SubElement(style, "LineStyle")
        ElementTree.SubElement(line, "color").text = color
        ElementTree.SubElement(line, "width").text = "2"
    for feature in features["features"]:
        properties, geometry = feature["properties"], feature["geometry"]
        placemark = ElementTree.SubElement(document, "Placemark")
        ElementTree.SubElement(placemark, "name").text = _XML_INVALID.sub("\ufffd", properties["name"])
        coords = geometry["coordinates"]
        if geometry["type"] == "Point":
            add_coordinates(placemark, "Point", [coords])
        else:
            ElementTree.SubElement(placemark, "styleUrl").text = "#" + properties["kind"]
            if geometry["type"] == "MultiLineString":
                parent = ElementTree.SubElement(placemark, "MultiGeometry")
                for segment in coords:
                    add_coordinates(parent, "LineString", segment)
            else:
                add_coordinates(placemark, "LineString", coords)
    ElementTree.ElementTree(root).write(target, encoding="utf-8", xml_declaration=True)


# Build the geographic view from the embedded GeoJSON. All user strings stay in
# textContent; no basemap images, remote scripts or tiles are needed to view it.
_MAP_SCRIPT = """
const {features} = JSON.parse(document.getElementById('map-data').textContent);
const svg = document.getElementById('map');
const [lon0, lat0] = features[0].geometry.coordinates;
const aspect = Math.cos(lat0 * Math.PI / 180);
const project = ([lon, lat]) => [((lon - lon0 + 540) % 360 - 180) * aspect, lat0 - lat];
let xMin = 0, xMax = 0, yMin = 0, yMax = 0;
const points = features.flatMap(({geometry, properties}) => {
  const coords = geometry.coordinates;
  const lines = geometry.type === 'MultiLineString' ? coords : [geometry.type === 'Point' ? [coords] : coords];
  return lines.map(line => {
    const xy = line.map(project);
    for (const [x, y] of xy) {
      xMin = Math.min(xMin, x); xMax = Math.max(xMax, x);
      yMin = Math.min(yMin, y); yMax = Math.max(yMax, y);
    }
    return {coords: line, xy, properties};
  });
});
const span = Math.max(xMax - xMin, yMax - yMin, 0.00005) * 1.2;
const width = span * 1.35;
const initial = [(xMin + xMax - width) / 2, (yMin + yMax - span) / 2, width, span];
const ns = 'http://www.w3.org/2000/svg';
const colors = {launch:'#243c51', landing:'#087f8c', diagnostic:'#b53333', center:'#b27626', ellipse:'#b27626', all_ellipse:'#b53333', all_bounds:'#636b76', low_risk_ellipse:'#087f8c', joint_bounds:'#243c51', risk:'#b53333'};
for (const {coords, xy, properties} of points) {
  const dot = xy.length === 1;
  const item = document.createElementNS(ns, dot ? 'circle' : 'polyline');
  const color = properties.color || colors[properties.kind];
  item.setAttribute('stroke', color);
  item.setAttribute('stroke-width', properties.kind === 'landing' ? '3' : dot ? '7' : '2');
  item.setAttribute('vector-effect', 'non-scaling-stroke');
  if (properties.kind === 'all_ellipse') item.setAttribute('stroke-dasharray','6 4');
  if (properties.kind === 'all_bounds') item.setAttribute('stroke-dasharray','2 4');
  if (properties.kind === 'joint_bounds') item.setAttribute('stroke-dasharray','8 3 2 3');
  item.setAttribute('fill', dot ? color : 'none');
  if (dot) {
    item.setAttribute('cx', xy[0][0]);
    item.setAttribute('cy', xy[0][1]);
    item.setAttribute('r', span * 1e-8);
  } else {
    item.setAttribute('points', xy.map(p => p.join(',')).join(' '));
  }
  const title = document.createElementNS(ns, 'title');
  title.textContent = properties.name + (dot ? ' · ' + coords[0].map(v => v.toFixed(6)).join(', ') : '');
  item.append(title);
  svg.append(item);
}
let view = [...initial];
const redraw = () => svg.setAttribute('viewBox', view.join(' '));
function zoom(factor) {
  const [x, y, w, h] = view;
  if (w * factor < width / 64 || w * factor > width * 8) return;
  view = [x + w * (1 - factor) / 2, y + h * (1 - factor) / 2, w * factor, h * factor];
  redraw();
}
document.getElementById('zoom-in').addEventListener('click', () => zoom(0.5));
document.getElementById('zoom-out').addEventListener('click', () => zoom(2));
document.getElementById('reset').addEventListener('click', () => { view = [...initial]; redraw(); });
redraw();
"""


def _map_html(result, geographic):
    config = result["config"]
    longitude, latitude = config["longitude_deg"], config["latitude_deg"]
    name = html.escape(result["project"]["name"])
    kinds = {feature['properties']['kind'] for feature in geographic['features']}
    summary = display_summary(result)
    primary = '主段 · ' if 'section_landings' in summary else ''
    extra = ''.join(f'<span style="border-color:{color}">{html.escape(part["label"])}及椭圆</span>'
                    for key, part, _, color in _children(summary)
                    if key in kinds)
    if 'joint_bounds' in kinds:
        extra += '<span style="border-color:#243c51">各段联合范围</span>'
    payload = json.dumps(geographic, ensure_ascii=True, allow_nan=False)
    payload = payload.replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026")
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{name} · 地理位置 · {APP_NAME}</title><style>{_STYLES}
#map{{width:100%;height:auto;aspect-ratio:1.35;background:#f3f7f8;border:1px solid #ccd8df}}
button{{margin-right:8px;padding:5px 12px}}.legend{{display:flex;flex-wrap:wrap;gap:16px}}
.legend span{{border-left:4px solid;padding-left:6px}}</style></head>
<body><p><a href="report.html">返回落点散布报告</a></p><h1>{name} · 地理位置</h1>
<p>发射点经度 {longitude:.6f}°，纬度 {latitude:.6f}°。图中上方为北。{_GEOGRAPHIC_NOTE}</p>
<div><button type="button" id="zoom-in">放大</button><button type="button" id="zoom-out">缩小</button>
<button type="button" id="reset">复位</button></div>
<p class="legend"><span style="border-color:#243c51">发射点</span>
<span style="border-color:#087f8c">{primary}有效落点</span><span style="border-color:#b27626">{primary}质心及样本覆盖椭圆</span>
<span style="border-color:#b53333">{primary}越界落点及全部样本椭圆</span><span style="border-color:#636b76">{primary}全部数值落点范围</span>
<span style="border-color:#b53333">用户风险区</span>{extra}</p>
<svg id="map" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="经纬度落点图"></svg>
<p><a href="https://www.openstreetmap.org/?mlat={latitude:.6f}&amp;mlon={longitude:.6f}#map=16/{latitude:.6f}/{longitude:.6f}">
在 OpenStreetMap 查看发射点</a></p>
{_summary_html(result)}
<p>{MODEL_NOTE} {STATISTICS_NOTE}</p>
<script id="map-data" type="application/json">{payload}</script><script>{_MAP_SCRIPT}</script>
</body></html>"""


def _csv_cell(value):
    if isinstance(value, str) and (
        value.startswith(("\t", "\r", "\n"))
        or _FORMULA_PREFIX.match(value)
    ):
        return "'" + value
    return value


def _write_sections_csv(sections, target):
    columns = ('section', 'label', 'count', 'unknown', 'not_released', 'east_min_m', 'east_max_m',
               'north_min_m', 'north_max_m', 'max_distance_m', 'radius95_m', 'center_east_m',
               'center_north_m', 'semi_major_m', 'semi_minor_m', 'angle_deg', 'coverage', 'predictive',
               'trials', 'complete_trials', 'incomplete_trials')
    risk = ('name', 'east_m', 'north_m', 'radius_m', 'hits', 'misses', 'unknown', 'total', 'fraction',
            'min_fraction', 'max_fraction')
    with target.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow((*columns, *('zone_'+k for k in risk)))
        for key, part in [*sections['parts'].items(), ('joint', dict(sections['joint'], label='各段联合'))]:
            info = dict(part, section=key, **(part['bounds'] or {}), **(part.get('ellipse') or {}))
            for zone in part['risks'] or [{}]:
                writer.writerow([_csv_cell(info.get(k)) for k in columns] + [_csv_cell(zone.get(k)) for k in risk])


def export_dispersion(result, directory):
    """Write an offline report and optional geographic views, then return report.html."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    json_text = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
    config = result["config"]
    has_coordinates = config["latitude_deg"] is not None and config["longitude_deg"] is not None
    geographic = _geographic_features(result) if has_coordinates else None
    out = Path(directory)
    out.mkdir(parents=True, exist_ok=True)
    manifest = out / '.nebula-dispersion-artifacts.json'
    owned = {}
    try:
        prior = json.loads(manifest.read_text(encoding='utf-8'))
        if isinstance(prior, dict) and prior.get('producer') in (APP_NAME + '.dispersion', 'NebulaRocket.dispersion'):
            owned = prior.get('geographic_sha256', {})
            if not isinstance(owned, dict):
                owned = {}
    except (OSError, ValueError):
        pass
    (out / "result.json").write_text(json_text, encoding="utf-8")
    sections = display_summary(result).get('section_landings')
    if sections:
        _write_sections_csv(sections, out / 'sections.csv')
    with (out / "trials.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        trials, inputs = _TRIAL_COLUMNS, _INPUT_COLUMNS
        if any('recovery_trigger_time_s' in r or 'peak_height_m' in r for r in result['trials']):
            trials += ('liftoff_detected_time_s','recovery_confirmation_time_s','recovery_confirmation_altitude_m',
                       'recovery_filtered_height_m','recovery_sample_count','recovery_sample_noise_m',
                       'recovery_elapsed_s','recovery_compensation_m','recovery_threshold_m','recovery_pressure_error_m',
                       'recovery_trigger_time_s','recovery_trigger_altitude_m','recovery_trigger_reason',
                       'deployment_time_s','canopy_exit_airspeed_m_s','canopy_exit_q_pa','canopy_exit_flow_angle_deg',
                       'peak_height_m','apogee_time_s','primary_apogee_m','primary_apogee_time_s',
                       'target_error_m','max_drift_m',
                       'max_opening_load_n','line_margin_n','bay_margin_n')
        if sections:
            if any(key.startswith('booster_') for key in sections['parts']):
                trials += ('stage_count', 'stage_separations', 'initial_mass_kg')
            for key in sections['parts']:
                if key != 'primary':
                    trials += tuple(key+'_'+field for field in
                                    ('status', 'apogee_m', 'apogee_time_s', 'east_m', 'north_m', 'landing_time_s',
                                     'landing_speed_m_s', 'landing_energy_j', 'mass_kg'))
                    trials += (key+('_release_time_s' if key.startswith('booster_') else '_opening_load_estimate_n'),)
        elif 'peak_height_m' in trials:
            trials += tuple(part+'_'+field for part in ('upper','payload') for field in
                            ('status','apogee_m','apogee_time_s','east_m','north_m','landing_time_s','landing_speed_m_s',
                             'landing_energy_j','opening_load_estimate_n'))
        if any('recovery_inertial_skew_s' in r for r in result['trials']):
            trials += ('recovery_inertial_skew_s', 'recovery_accel_bias_m_s2')
        if any('recovery_accel_errors_enabled' in r for r in result['trials']):
            trials += ('recovery_accel_errors_enabled', 'recovery_accel_scale_pct',
                       'recovery_accel_effective_scale_pct', 'recovery_accel_offset_mg',
                       'recovery_accel_pad_zero', 'recovery_accel_pad_correction_m_s2',
                       'recovery_accel_rest_error_m_s2')
        inputs += tuple(key for key in ('inflation_time_offset_s','sensor_bias_m','burn_time_factor','static_pressure_cp_offset')
                        if any(key in r['inputs'] for r in result['trials']))
        writer.writerow(trials + inputs)
        for row in result["trials"]:
            fields={**(row.get('assessment') or {}),**row}
            fields.update({'grid_check_'+k:v for k,v in row.get('grid_check',{}).items()})
            fields.update({'reference_check_'+k:v for k,v in row.get('reference_check',{}).items()})
            values = [fields.get(key) for key in trials] + [row["inputs"].get(key) for key in inputs]
            writer.writerow([_csv_cell(value) for value in values])

    with (out / "model_sensitivity_by_angle.csv").open("w",encoding="utf-8-sig",newline="") as stream:
        csv.writer(stream).writerows(csv_rows(_notice_rates(result)))

    for kind in PLOT_TITLES:
        fig = make_figure(result, kind)
        FigureCanvasAgg(fig)
        fig.savefig(out / f"{kind}.png", dpi=150)
        fig.savefig(out / f"{kind}.svg")
        fig.clear()

    if geographic is not None:
        (out / "landing.geojson").write_text(json.dumps(geographic, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        _write_kml(result, geographic, out / "landing.kml")
        (out / "map.html").write_text(_map_html(result, geographic), encoding="utf-8")
    # Remove only unchanged optional outputs recorded by a previous successful export.
    optional = ("landing.geojson", "landing.kml", "map.html", "sections.csv")
    current = [name for name in optional if (sections if name == 'sections.csv' else geographic)]
    for filename in set(optional) - set(current):
        artifact = out / filename
        if (filename in owned and artifact.is_file() and not artifact.is_symlink()
                and hashlib.sha256(artifact.read_bytes()).hexdigest() == owned[filename]):
            artifact.unlink()

    report = out / "report.html"
    report.write_text(_report_html(result, geographic is not None), encoding="utf-8")
    hashes = {name: hashlib.sha256((out/name).read_bytes()).hexdigest() for name in current}
    manifest.write_text(json.dumps(dict(producer=APP_NAME + '.dispersion', geographic_sha256=hashes)),
                        encoding='utf-8')
    return report
