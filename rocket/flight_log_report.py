"""Portable presentation of measured/simulated channels in the existing report."""

from html import escape

from .flight_log import METRICS


def _number(x):
    return "—" if x is None else f"{x:.5g}"


def _diagnosis(d):
    if not d:
        return ""
    notes = "".join(f"<p>{escape(s)}</p>" for s in d["notes"])
    title = '<h3 id="flight-diagnosis">上升段误差分解</h3>'
    if d["status"] == "unavailable":
        return title + notes
    gap = d["equivalent_gap_pct"]
    conclusion = (
        "动力段存在等效缺口"
        if d["power_deficit"]
        else "动力段等效输入偏高"
        if gap < -2
        else "未检出明显动力段缺口"
    )
    rows = []
    for key, label in (
        ("axial_integral_m_s", "动力段轴向比力积分 / (m/s)"),
        ("vertical_delta_v_m_s", "近竖直速度增量估计 / (m/s)"),
        ("burnout_s", "触发至燃尽 / s"),
        ("cda_m2", "滑行等效阻力面积 / m²"),
    ):
        a, b = d.get("measured_" + key), d.get("simulated_" + key)
        values = (a, b, None if a is None else b - a)
        rows.append(
            f"<tr><th>{label}</th>"
            + "".join(f"<td>{_number(v)}</td>" for v in values)
            + "</tr>"
        )
    pressure = "含气压记录" if d["pressure_available"] else "未提供气压，按工程大气估算"
    limits = "、".join(d["unknown_limits"])
    caveat = f"。{limits}未声明量程，不能完全排除饱和" if limits else ""
    coast = ""
    if d["status"] == "ok":
        coast = (
            f"<p>滑行段 {_number(d['coast_start_s'])}–{_number(d['coast_stop_s'])} s，"
            f"高度拟合 RMS {_number(d['coast_rms_m'])} m。"
            f"等效阻力面积相对仿真 {d['cda_difference_pct']:+.2f}%，仅适用于近竖直滑行。</p>"
        )
    return (
        title + f"<p><strong>{conclusion}</strong>。等效总冲缺口 {gap:+.2f}%，"
        f"轴向积分缺口 {d['axial_gap_pct']:+.2f}%。两项均以仿真为分母，正数表示实测较小。</p>"
        "<table><tr><th>指标</th><th>记录估计</th><th>仿真</th><th>仿真减估计</th></tr>"
        + "".join(rows)
        + "</table>"
        f"<p>起飞前轴向 {_number(d['pad_g'])} g，采样约 {_number(d['sample_hz'])} Hz，"
        f"动力段横向 RMS {_number(d['lateral_rms_g'])} g。{pressure}{caveat}。</p>"
        + coast
        + notes
        + "<p>积分从各自触发至燃尽。速度增量估计按机体轴近竖直，从比力积分减去标准重力加速度与时长之积。转弯或大倾角时不适用。燃尽和等效总冲由轴向波形估计，未回写工程。"
        "本页为事后排查，不能用来证明预测精度。</p>"
    )


def render(log, directory, figure):
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    stats = log["summary"]
    header = (
        "<h2>主段飞控核对</h2>"
        f"<p>{escape(log['source_name'])} · 机体 +Z 指向箭头。在各自时钟中取连续三帧轴向比力超过 2g 的首帧为零时刻。"
        f"实测 {_number(stats['log_trigger_s'])} s，仿真 {_number(stats['simulation_trigger_s'])} s。"
        f"共同上升段 {stats['samples']} 帧。差值为仿真减实测，缺测项以长横线表示。</p>"
    )
    rows = []
    for k, name in (
        ("apogee_m", "峰高 / m"),
        ("apogee_time_s", "峰时 / s"),
        ("rail_exit_speed_m_s", "离轨速度 / (m/s)"),
        ("landing_east_m", "落点东向 / m"),
        ("landing_north_m", "落点北向 / m"),
    ):
        cells = "".join(
            f"<td>{_number(stats[prefix + k])}</td>"
            for prefix in ("measured_", "simulated_", "difference_")
        )
        rows.append(f"<tr><th>{name}</th>{cells}</tr>")
    table = (
        "<table><tr><th>指标</th><th>实测</th><th>仿真</th><th>差值</th></tr>"
        + "".join(rows)
        + "</table>"
        f"<p>峰高绝对百分误差 {_number(stats['apogee_absolute_pct'])} %　"
        f"落点水平距离差 {_number(stats['landing_error_m'])} m</p>"
    )
    table += _diagnosis(log.get("diagnosis"))
    warnings = "".join(f"<p>{escape(w)}</p>" for w in log["warnings"])
    if not log["aligned"]:
        return header + table + warnings
    fig = figure(figsize=(10, 7), layout="constrained")
    FigureCanvasAgg(fig)
    axes = fig.subplots(3, 1, sharex=True)
    t = [r["time_s"] for r in log["aligned"]]
    for ax, (key, label, unit) in zip(axes, METRICS, strict=True):
        for prefix, name, color, style in (
            ("measured_", "实测", "#00736c", "-"),
            ("simulated_", "仿真", "#b44c25", "--"),
        ):
            ax.plot(
                t,
                [r[prefix + key] for r in log["aligned"]],
                style,
                label=name,
                color=color,
                lw=1.35,
            )
        ax.set_ylabel(unit)
        ax.set_title(
            f"{label}    RMSE {_number(stats['rmse_' + key])} {unit}",
            loc="left",
            fontsize=12,
        )
        ax.grid(alpha=0.2)
    axes[0].legend(ncol=2, loc="best")
    axes[-1].set_xlabel("相对起飞阈值时刻 / s")
    fig.savefig(directory / "flight_log.png", dpi=150)
    fig.clear()
    return (
        header
        + table
        + warnings
        + '<img src="flight_log.png" alt="滚转、总角速度及轴向比力对照">'
        '<p><a href="flight_log.csv">查看对齐后的逐帧数据</a>。模型比力取主段重心，未补偿传感器偏心和温漂。</p>'
    )
