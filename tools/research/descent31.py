"""Retrospective altitude crossings in two pinned public records. No fitting."""

import argparse
from dataclasses import replace
import hashlib
import json
from pathlib import Path

import numpy as np

from rocket.kernel import integrate_flight
from rocket.models import build_models
from rocket.motor import build_motor
from rocket.numerics import tight_lsoda, with_preset
from tools.public_flight_validation import PIN, SOURCES, fixture, tangent_model
from tools.rules_dataset import DATA, digest, write_json

LEVELS = (400, 200, 100, 50)


def crossings(times, heights, levels=LEVELS):
    """Keep all downward crossings after the peak, including repeated crossings."""
    t, h = np.asarray(times, float), np.asarray(heights, float)
    if (
        t.ndim != 1
        or t.shape != h.shape
        or len(t) < 2
        or not np.isfinite([t, h]).all()
        or not (np.diff(t) > 0).all()
    ):
        raise ValueError("Expected finite samples in strictly increasing time order")
    after = np.arange(len(t) - 1) >= h.argmax()
    out = {}
    for level in levels:
        k = np.flatnonzero(after & (h[:-1] > level) & (h[1:] <= level))
        if not len(k):
            raise ValueError(("Missing descent crossing", level))
        out[level] = (
            t[k] + (t[k + 1] - t[k]) * (h[k] - level) / (h[k] - h[k + 1])
        ).tolist()
    return out


def durations(points):
    # Differences eliminate a constant clock offset. A repeated crossing
    # must not turn a transient altimeter excursion into a chosen target.
    return {
        f"{a}-{b}": [
            end - start for start in points[a] for end in points[b] if end > start
        ]
        for a, b in [
            *zip(LEVELS[:-1], LEVELS[1:], strict=True),
            (200, 50),
            (LEVELS[0], LEVELS[-1]),
        ]
    }


def replay(name, axis=None):
    project, weather, samples, mass = fixture(name)
    # The private audit tolerance is stricter than the project file range.
    # Build one motor from the original validated input for all three runs.
    motor = build_motor(project)
    t, h = samples.T
    measured = crossings(t, h)
    observed = durations(measured)
    row = dict(
        project_sha256=digest(project),
        samples=len(t),
        observed_crossings_s=measured,
        observed_durations_s=observed,
        observed_peak_m=float(h.max()),
        profiles={},
    )
    for mode in ("published", "builtin_fixed", "builtin_tight"):
        p, models = project, None
        if mode == "published":
            models = replace(
                build_models(p),
                mass=mass,
                atmosphere=weather,
                aerodynamics=tangent_model(p, False),
            )
        elif mode == "builtin_fixed":
            p = with_preset(project, "fixed")
        else:
            p = tight_lsoda(project)
        times = np.arange(0.0, p["solver"]["max_time_s"], 0.01)
        f = integrate_flight(
            p,
            motor,
            models=models,
            retain_samples=False,
            observation_times=times,
        )
        solver = "fixed-DOP853" if mode == "builtin_fixed" else "LSODA"
        if (
            f["status"] != "landed"
            or f["fixed_fallback"]
            or f["solver_id"] != solver
            or ("main_deployment" in [e["event"] for e in f["events"]])
            != (name == "ndrt")
        ):
            raise ValueError((name, mode, f["status"], f["solver_id"]))
        points = crossings(times, f["observed_heights_m"])
        if any(len(r) != 1 for r in points.values()):
            raise ValueError("Ambiguous simulated crossing")
        predicted = {k: v[0] for k, v in durations(points).items()}
        row["profiles"][mode] = dict(
            solver=f["solver_id"],
            peak_m=f["summary"]["apogee_m"],
            crossings_s=points,
            durations_s=predicted,
            signed_error_s={
                k: [predicted[k] - v for v in vv] for k, vv in observed.items()
            },
        )
        if axis is not None and mode == "builtin_fixed":
            plot(axis, name, row, (t, h), (times, np.asarray(f["observed_heights_m"])))
    return row


def plot(axis, name, row, observed, fixed):
    navy, teal, orange = "#17344b", "#00786f", "#c24e24"
    for (t, h), levels, label, color, style in [
        (observed, row["observed_crossings_s"], "高度计记录", teal, "-"),
        (
            fixed,
            row["profiles"]["builtin_fixed"]["crossings_s"],
            "固定网格",
            orange,
            "--",
        ),
    ]:
        start, end = levels[400][0], levels[50][0]
        interval = (t > start) & (t < end)
        x = np.r_[0.0, t[interval] - start, end - start]
        y = np.r_[400.0, h[interval], 50.0]
        axis.plot(
            x, y, style, lw=2.25, label=f"{label}  {end - start:.2f} 秒", color=color
        )
        axis.scatter([end - start], [50], s=30, color=color, zorder=4)
    axis.set_title(
        "NDRT 2020   双伞" if name == "ndrt" else "Bella Lui   单伞",
        loc="left",
        color=navy,
        size=14,
        pad=14,
        weight="bold",
    )
    axis.set(ylim=(25, 425), xlim=(0, 30), yticks=[50, 100, 200, 300, 400])
    axis.tick_params(length=0, pad=6, colors=navy)
    axis.set_xlabel("下降至 400 米后的时间（秒）", labelpad=9, color=navy)
    axis.set_axisbelow(True)
    axis.grid(axis="y", color="#dce5ea")
    axis.spines[:].set_visible(False)
    axis.legend(
        frameon=True, framealpha=1, edgecolor="none", loc="upper right", labelcolor=navy
    )


def run(chart=None):
    manifest = json.loads((DATA / "public_flight_evaluation.json").read_bytes())
    if manifest["source_commit"] != PIN:
        raise ValueError("Different source revision")
    for name, expected in manifest["source_files"].items():
        if hashlib.sha256((SOURCES / name).read_bytes()).hexdigest() != expected:
            raise ValueError(("Source drift", name))
    axes = [None, None]
    if chart is not None:
        from rocket.report import _figure_class
        from matplotlib import rcParams

        fig = _figure_class()(figsize=(11.8, 4.7))
        rcParams.update({"svg.fonttype": "none", "svg.hashsalt": "rfs31"})
        axes = fig.subplots(1, 2)
        fig.subplots_adjust(left=0.075, right=0.97, bottom=0.18, top=0.85, wspace=0.19)
        axes[0].set_ylabel("离地高度（米）", labelpad=8, color="#17344b")
    cases = {k: replay(k, ax) for k, ax in zip(("ndrt", "bella"), axes, strict=True)}
    if chart is not None:
        fig.savefig(chart, dpi=150, metadata={"Date": None})
        if chart.suffix == ".svg":
            lines = chart.read_text(encoding="utf-8").splitlines()
            chart.write_text(
                "".join(s.rstrip() + "\n" for s in lines), encoding="utf-8"
            )
    return dict(
        kind="Retrospective descent, two known flights, no fitting or GPS scoring",
        source_commit=PIN,
        heights_m=LEVELS,
        analysis_step_s=0.01,
        cases=cases,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--plot", type=Path)
    args = parser.parse_args()
    write_json(args.output, run(args.plot))
