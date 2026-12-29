"""Portable presentation of measured/simulated channels in the existing report."""

from html import escape

from .flight_log import METRICS


def _number(x):
    return "—" if x is None else f"{x:.5g}"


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
