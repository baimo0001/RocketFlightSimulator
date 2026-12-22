"""Draw the NDRT wind, altimeter and held-out descent checks."""

import argparse
import csv
import json
from pathlib import Path

import numpy as np

from rocket.report import _figure_class


def plot(stem, path):
    from matplotlib import rc_context

    data = json.loads(stem.with_suffix(".json").read_bytes())
    with stem.with_suffix(".csv").open(encoding="utf-8") as handle:
        series = list(csv.DictReader(handle))
    models = data["models"]
    ink, gray, teal, red, line = "#15374b", "#506b7e", "#00786c", "#bd4b1c", "#dae5eb"
    fig = _figure_class()(figsize=(12.8, 8.65))
    fig.text(
        0.038,
        0.937,
        "NDRT 2020    |    实测降速下，模型在 50 m 前已减速过多",
        size=18,
        weight="bold",
        color=ink,
    )
    fig.text(
        0.039,
        0.895,
        "公开 CdA 保持不变。只用 167.64 → 50 m 的 140 个有效高度点拟合，以下两段留作检查。误差为仿真用时减去记录用时。",
        color=gray,
        size=11,
    )
    height = fig.add_axes([0.075, 0.55, 0.466, 0.25])
    errors = fig.add_axes([0.674, 0.55, 0.287, 0.25])
    wind = fig.add_axes([0.075, 0.13, 0.396, 0.24])
    lag = fig.add_axes([0.562, 0.13, 0.399, 0.24])
    for ax, title in zip(
        (height, errors, wind, lag),
        (
            "原始高度在约 40 m 才明显转缓",
            "持续下沉气流使下一段过快",
            "只改变垂直风，重新拟合 T",
            "只改变高度计响应，重新拟合 T",
        ),
        strict=True,
    ):
        ax.spines[:].set_visible(False)
        ax.grid(axis="x" if ax == errors else "y", color=line, lw=0.8)
        ax.set_axisbelow(True)
        ax.tick_params(length=0, pad=6, colors=gray, labelsize=9.6)
        ax.set_title(title, loc="left", color=ink, fontsize=12.5, weight="bold", pad=18)

    t = np.array([float(row["raven_s"]) for row in series])
    start, end = [data["observed_s"][str(k)][0] for k in (50, 40)]
    height.axvspan(start, end, color="#e7f3f1")
    height.set(xlim=(71.4, 78), ylim=(23, 66), yticks=[25, 30, 40, 50, 60])
    height.set_xlabel("Raven 1 记录时间（s）", color=gray)
    height.set_ylabel("示高（m）", color=ink)
    for key, color, style, name in (
        ("raven_agl", ink, ".", "记录"),
        ("speed", teal, "-", "实测初速"),
        ("wind_-2", red, "--", "下沉 2 m/s"),
    ):
        height.plot(
            t,
            [float(row[key + "_m"]) for row in series],
            style,
            color=color,
            lw=2,
            ms=4.8,
            label=name,
        )
    turn = data["tail"]["breaks"]["60-25"]
    x, y = turn["knot_s"][0], turn["knot_m"][0]
    height.annotate(
        f"{x:.2f} s · {y:.1f} m",
        xy=(x, y),
        xytext=(74.86, 54),
        color=ink,
        fontsize=10,
        arrowprops=dict(arrowstyle="->", color=ink, lw=1.1),
    )
    height.text((start + end) / 2, 60, "50 → 40 m", ha="center", size=9.8, color=teal)
    height.legend(
        loc="lower left",
        fontsize=9,
        ncol=3,
        frameon=False,
        handlelength=1.7,
        columnspacing=1.1,
    )

    groups = ("previous", "speed", "pulse_lag", "wind_-2")
    ticks = np.arange(4)[::-1]
    errors.axvline(0, color=gray, lw=1)
    errors.set(
        ylim=(-0.65, 4.1),
        xlim=(-1.57, 1),
        yticks=ticks,
        yticklabels=["上一轮", "实测初速", "响应 0.18 s", "下沉 2 m/s"],
        xticks=[-1.5, -1, -0.5, 0, 0.5, 1],
    )
    for span, offset, color in [("50-40", 0.18, teal), ("40-25", -0.18, red)]:
        vals = [models[key]["residual_s"][span] for key in groups]
        bars = errors.barh(
            ticks + offset,
            vals,
            height=0.28,
            color=color,
            label=span.replace("-", " → ") + " m",
        )
        errors.bar_label(bars, fmt="%+.2f", color=color, padding=3, fontsize=9)
    errors.legend(ncol=2, loc="upper left", fontsize=9, frameon=False, handlelength=1.1)
    errors.set_xlabel("用时误差（s）", color=gray)

    for ax, scan, key, xlabel in [
        (wind, "wind", "wind_up_m_s", "垂直风（m/s）　向上为正"),
        (lag, "lag", "lag_s", "一阶响应时间常数（s）"),
    ]:
        series_p = [models[k]["parameters"] for k in data["scans"][scan]]
        ax.plot(
            [p[key] for p in series_p],
            [p["fill_s"] for p in series_p],
            "o-",
            color=teal,
            lw=2,
            ms=5,
        )
        ax.set_ylim(5.8, 17)
        ax.set_yticks([6, 8, 10, 12, 14, 16])
        ax.set_ylabel("等效充气 T（s）", color=ink)
        ax.set_xlabel(xlabel, color=gray)
    for ax, name, textpos in [
        (wind, "speed", (0.32, 9.5)),
        (wind, "wind_-2", (-2.85, 10.5)),
        (lag, "pulse_lag", (0.055, 13.5)),
        (lag, "lag_free", (0.53, 10.5)),
    ]:
        p = models[name]["parameters"]
        x = p["wind_up_m_s"] if ax == wind else p["lag_s"]
        y = p["fill_s"]
        ax.scatter([x], [y], s=50, c=red, ec="white", lw=1, zorder=5)
        label = f"{y:.2f} s" if ax == wind else f"τ = {x:.2f} s\nT = {y:.2f} s"
        ax.annotate(
            label,
            (x, y),
            xytext=textpos,
            color=red,
            fontsize=10,
            arrowprops=dict(arrowstyle="-", color=red, lw=0.8),
        )
    lag.axvspan(
        *sorted(
            [models[k]["parameters"]["lag_s"] for k in data["scans"]["pulse_range"]]
        ),
        color="#e7f3f1",
        zorder=-1,
    )
    lag.text(0.31, 15.4, "浅色带为突跳恢复拟合的范围", color=gray, fontsize=10)
    fig.text(
        0.039,
        0.023,
        "下排固定触发到拉直为 1 s，降速取触发前 5 s 的稳健斜率。垂直风和仪器响应均为假设，曲线不能确定伞面实际张满时刻。",
        fontsize=10,
        color=gray,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    with rc_context({"svg.fonttype": "none", "svg.hashsalt": "ndrt-response"}):
        fig.savefig(
            path, dpi=150, metadata={"Date": None} if path.suffix == ".svg" else {}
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
