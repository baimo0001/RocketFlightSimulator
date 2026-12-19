"""Render the four prespecified relative-variability curves from a study summary."""

import argparse
import json
from pathlib import Path

import matplotlib as mpl

mpl.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter, MaxNLocator, NullLocator

TITLES = {
    "mean_distance_m": "平均水平距离",
    "cov_det_m4": "协方差行列式",
    "full_m2": "全样本描述椭圆面积",
    "split_m2": "拆分椭圆面积",
}
METHODS = (("random", "伪随机", "#b35119", "s"), ("sobol", "加扰 Sobol", "#006c80", "o"))
SIZES = (128, 256, 512, 1024, 2048)


def render(data, output):
    mpl.rcParams.update(
        {
            "font.family": [
                "DejaVu Sans",
                "Hiragino Sans GB",
                "Noto Sans CJK SC",
                "Microsoft YaHei",
                "PingFang SC",
            ],
            "font.size": 10,
        }
    )
    from matplotlib.font_manager import fontManager

    installed = {f.name for f in fontManager.ttflist}
    mpl.rcParams["font.family"] = [
        name for name in mpl.rcParams["font.family"] if name in installed
    ]
    values = {(r["method"], r["n"]): r["metrics"] for r in data["curves"]}
    if data["seeds"] != 100 or data["flights"] != 409600:
        raise ValueError("Use the complete sequence of prefixes")
    fig, axs = plt.subplots(2, 2, figsize=(11.6, 7.7), dpi=150)
    fig.subplots_adjust(top=0.812, bottom=0.119, left=0.079, right=0.947, hspace=0.51, wspace=0.28)
    fig.text(0.027, 0.937, "落点统计量随样本量的变化", size=20, weight="bold", color="#162d42")
    fig.text(
        0.028,
        0.89,
        "100 个种子   /   固定网格   /   无阵风       纵轴为跨种子的相对标准差（越低越稳定）",
        size=11,
        color="#405567",
    )
    for ax, (key, title) in zip(axs.flat, TITLES.items(), strict=True):
        for mode, label, color, marker in METHODS:
            ys = [values[(mode, n)][key]["rsd"] for n in SIZES]
            ax.plot(
                range(len(SIZES)),
                ys,
                label=label,
                color=color,
                marker=marker,
                ls="--" if mode == "random" else "-",
                markersize=6,
                linewidth=2.1,
                markeredgecolor="white",
                markeredgewidth=0.8,
            )
        ax.set_xlim(-0.13, 4.13)
        if key == "mean_distance_m":
            ax.set_yscale("log")
            ax.set_ylim(2e-5, 0.055)
            ax.set_yticks(
                [3e-5, 1e-4, 3e-4, 1e-3, 3e-3, 1e-2, 3e-2],
                ["0.003%", "0.01%", "0.03%", "0.1%", "0.3%", "1%", "3%"],
            )
            ax.yaxis.set_minor_locator(NullLocator())
            title += "（对数刻度）"
        else:
            top = ax.get_ylim()[1] * 1.075
            ax.set_ylim(bottom=-0.035 * top, top=top)
            ax.yaxis.set_major_formatter(PercentFormatter(xmax=1, decimals=1))
            ax.yaxis.set_major_locator(MaxNLocator(nbins=4))
        ax.set_xticks(range(5), [str(n) for n in SIZES])
        ax.set_title(title, loc="left", fontsize=13, pad=10, color="#162d42", weight="bold")
        ax.tick_params(axis="both", length=0, pad=6, colors="#42566a")
        ax.set_axisbelow(True)
        ax.grid(axis="y", color="#dce3ea", linewidth=0.8)
        for side in ax.spines.values():
            side.set_visible(False)
    fig.legend(
        *axs[0, 0].get_legend_handles_labels(),
        loc="upper right",
        ncol=2,
        bbox_to_anchor=(0.968, 0.982),
        frameon=False,
        fontsize=11,
        handlelength=3,
    )
    fig.text(
        0.028,
        0.029,
        "横轴为每次重复的飞行数 N，按 2 倍递增。各图纵轴刻度不同。每个种子内复用同一序列的前 N 点。",
        color="#405567",
        size=10,
    )
    fig.savefig(output, facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("summary", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    render(json.loads(args.summary.read_text()), args.output)
