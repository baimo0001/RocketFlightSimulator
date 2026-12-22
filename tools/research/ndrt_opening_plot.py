"""Draw the NDRT height and main-area comparison from archived fit outputs."""

import argparse
import json
from pathlib import Path

import numpy as np

from rocket.report import _figure_class


def plot(stem, path):
    from matplotlib import rc_context

    data = json.loads(stem.with_suffix(".json").read_bytes())
    series = np.genfromtxt(
        stem.with_suffix(".csv"),
        delimiter=",",
        names=True,
        dtype=None,
        encoding="utf-8",
    )
    t = series["raven_s"]
    models = data["models"]
    step = models["step_joint"]
    ramp = models["ramp_joint"]
    ink, gray, teal, rust, light = "#18374b", "#476477", "#00786e", "#c24d1d", "#dce6ec"
    fig = _figure_class()(figsize=(12, 8))
    height = fig.add_axes([0.081, 0.528, 0.886, 0.325])
    drag = fig.add_axes([0.081, 0.146, 0.407, 0.245])
    error = fig.add_axes([0.585, 0.146, 0.382, 0.245])
    fig.text(
        0.041,
        0.934,
        "NDRT 2020   |   主伞阻力逐步建立，两个高度区间的偏差都缩小",
        color=ink,
        weight="bold",
        size=17,
    )
    fig.text(
        0.041,
        0.885,
        "两种模型各拟合一个时间参数，均保留公开 CdA。按 167.64 m 对齐，灰带外共 140 个原始高度点。图例列出高度均方根误差。",
        color=gray,
        size=10.5,
    )
    for ax in (height, drag, error):
        ax.spines[:].set_visible(False)
        ax.grid(axis="y", color=light, lw=0.8)
        ax.set_axisbelow(True)
        ax.tick_params(length=0, pad=5, colors=gray, labelsize=9.6)
    height.set(
        xlim=(65.1, 73.45),
        ylim=(34, 179),
        yticks=[50, 80, 110, 140, 170],
        xticks=np.arange(65.5, 73.5),
    )
    height.set_ylabel("离地高度（m）", color=ink)
    top = t <= data["observed_crossings_s"]["50"][0]
    height.axvspan(
        *data["masks"]["excluded_after_through_s"], color="#e7edf0", zorder=-1
    )
    height.plot(
        t[top],
        series["raven_agl_m"][top],
        color=ink,
        lw=1.5,
        marker=".",
        markersize=3,
        label="Raven 1 原始高度",
    )
    for name, color, style, label in [
        ("step_joint", rust, "--", "单纯延时"),
        ("ramp_joint", teal, "-", "渐进充气"),
    ]:
        height.plot(
            t[top],
            series[name + "_m"][top],
            style,
            color=color,
            lw=2.35,
            label=f"{label}   {models[name]['height_rmse_m']['combined']:.2f} m",
        )
    height.legend(
        loc="upper right",
        frameon=False,
        ncol=3,
        labelcolor=ink,
        fontsize=10,
        bbox_to_anchor=(1, 0.92),
    )
    for level in (80, 50):
        crossing = data["observed_crossings_s"][str(level)][0]
        height.vlines(crossing, 34, level, colors=gray, linestyles=":", linewidths=1)
        height.scatter([crossing], [level], color=ink, zorder=4, s=21)
        height.text(
            crossing - 0.08,
            level - (19 if level == 80 else 11),
            f"{level} m",
            color=ink,
            ha="right",
            fontsize=10,
        )
    height.text(
        65.77, 67, "异常读数\n不参与拟合", ha="center", color=gray, fontsize=9.5
    )
    height.set_xlabel("记录时间（s）", color=ink, labelpad=7)
    drag.set_title(
        "主伞有效 CdA 占公开值的比例", color=ink, fontsize=12, loc="left", pad=14
    )
    drag.set(
        xlim=(65, 76.5),
        ylim=(-5, 108),
        xticks=np.arange(65, 77, 2),
        yticks=[0, 25, 50, 75, 100],
        yticklabels=["0%", "25%", "50%", "75%", "100%"],
    )
    drag.set_xlabel("记录时间（s）", color=ink, labelpad=7)
    jump = step["assumed_or_fitted_clock_s"]["taut"]
    drag.plot([65, jump, jump, 76.5], [0, 0, 100, 100], "--", lw=1.8, color=rust)
    drag.plot(t, series["ramp_joint_fraction"] * 100, color=teal, lw=2.5)
    for level in (80, 50):
        x = data["observed_crossings_s"]["167.64"][0] + ramp["durations_s"]["167.64-80"]
        if level == 50:
            x += ramp["durations_s"]["80-50"]
        y = ramp["main_fraction_at_model_crossing"][str(level)] * 100
        drag.scatter([x], [y], s=26, color=teal, zorder=4)
        drag.text(x + 0.25, y - 9, f"{level} m  {y:.0f}%", size=9.4, color=teal)
    drag.text(jump + 0.21, 85, "单纯延时", color=rust, size=9.5)
    drag.text(65.05, 39, "渐进充气", color=teal, size=9.5)
    drag.axvline(
        ramp["assumed_or_fitted_clock_s"]["taut"], ymax=0.33, color=teal, ls=":", lw=1.0
    )

    error.set_title(
        "固定上段用时后，80 → 50 m 还差多少秒",
        color=ink,
        fontsize=12,
        loc="left",
        pad=14,
    )
    error.set(
        xlim=(-0.5, 16.5),
        ylim=(-1.1, 3.35),
        xticks=np.arange(0, 17, 4),
        yticks=[-1, 0, 1, 2, 3],
    )
    error.set_ylabel("仿真减记录（s）", color=ink)
    error.set_xlabel("等效充气时间（s）", color=ink, labelpad=7)
    error.axhline(0, lw=1, color=gray)
    cases = data["matched_upper_profile"]
    error.plot(
        [s["fill_s"] for s in cases],
        [s["lower_residual_s"] for s in cases],
        "o-",
        color=ink,
        lw=1.6,
        markersize=4,
    )
    error.scatter([0], [cases[0]["lower_residual_s"]], s=36, color=rust, zorder=5)
    error.text(
        0.6,
        2.95,
        f"单纯延时  +{cases[0]['lower_residual_s']:.2f} s",
        color=rust,
        fontsize=9.5,
    )
    match = models["match_both"]["stages_s"]["taut_to_full"]
    error.scatter([match], [0], s=41, color=teal, zorder=5)
    error.text(match + 0.3, 0.33, f"{match:.2f} s", color=teal, fontsize=10)
    fig.text(
        0.043,
        0.028,
        "右图每个点都重新匹配 167.64 → 80 m 的用时。两段计时可以同时匹配，但高度计不能确认弹出、拉直或张满的实际时刻。",
        fontsize=9.5,
        color=gray,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    with rc_context({"svg.fonttype": "none", "svg.hashsalt": "ndrt-open"}):
        fig.savefig(
            path, dpi=160, metadata={"Date": None} if path.suffix == ".svg" else {}
        )
    if path.suffix == ".svg":
        lines = path.read_text(encoding="utf-8").splitlines()
        path.write_text("".join(s.rstrip() + "\n" for s in lines), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stem", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    plot(args.stem, args.output)
