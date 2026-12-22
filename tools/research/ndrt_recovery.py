"""NDRT 2020 Raven 1 recovery diagnostics with separate logger and model clocks."""

import argparse
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path

import numpy as np
from scipy.optimize import least_squares
from scipy.stats import theilslopes

from rocket.kernel import integrate_flight
from rocket.models import build_models
from rocket.motor import build_motor
from rocket.numerics import with_preset
from tools.public_flight_validation import PIN, SOURCES, fixture
from tools.research.descent31 import crossings
from tools.rules_dataset import DATA, write_json

# Record every downward crossing of 100 m, but never use this ambiguous boundary.
LEVELS = (
    800,
    600,
    400,
    250,
    200,
    182.88,
    167.64,
    100,
    80,
    60,
    50,
    40,
    35,
    30,
    25,
    20,
    10,
    5,
)
INTERVALS = (
    (400, 200),
    (200, 167.64),
    (167.64, 80),
    (80, 50),
    (200, 50),
    (400, 50),
    (50, 40),
    (40, 25),
    (25, 5),
)
PAPER = "23d9271db533f53eb91c778f67992c0ccbb0fd0f"


def source_audit():
    manifest = json.loads((DATA / "public_flight_evaluation.json").read_bytes())
    if manifest["source_commit"] != PIN:
        raise ValueError("Unexpected RocketPy revision")
    checks = {}
    for name, expected in manifest["source_files"].items():
        if name.startswith("ndrt_"):
            checks[name] = hashlib.sha256((SOURCES / name).read_bytes()).hexdigest()
            if checks[name] != expected:
                raise ValueError(("Source drift", name))
    # Compare with the two downloaded upstream blobs, retaining their own EOLs.
    csv = (SOURCES / "ndrt_flight.csv").read_bytes().removesuffix(b"\n")
    upstream = {
        "rocketpy": "5e64b446199988ac183b2f3965d76da27e57496bb2a33f78df73aa23fd18d7b8",
        "rocketpaper": "1cc15862ddb3367d09225037cfe8dd1f68687d1d2292ef7ecd5f2a344736d3f6",
    }
    for name, raw in (("rocketpy", csv), ("rocketpaper", csv.replace(b"\n", b"\r\n"))):
        if hashlib.sha256(raw).hexdigest() != upstream[name]:
            raise ValueError(("Raven 1 record mismatch", name))
    return dict(
        rocketpy_commit=PIN,
        rocketpaper_commit=PAPER,
        upstream_file_sha256=upstream,
        local_sha256=checks,
    )


def channel(time, values, state):
    if not np.isfinite([time, values]).all() or not (np.diff(time) > 0).all():
        raise ValueError("Non-finite channel or unordered time stamps")
    changes = np.r_[0, np.flatnonzero(state[1:] != state[:-1]) + 1]
    return dict(
        samples=len(time),
        first_s=time[0],
        last_s=time[-1],
        median_dt_s=float(np.median(np.diff(time))),
        max_dt_s=float(np.diff(time).max()),
        value_range=[values.min(), values.max()],
        bILBA=[[time[i], str(state[i])] for i in changes],
    )


def raven():
    raw = np.loadtxt(SOURCES / "ndrt_flight.csv", dtype=str, skiprows=1, delimiter=",")
    ta, acc, t, feet = raw[:, [0, 1, 3, 4]].astype(float).T
    z = feet * 0.3048
    return (
        t,
        z,
        dict(
            axial_g=channel(ta, acc, raw[:, 2]),
            agl_m=channel(t, z, raw[:, 5]),
            axial_samples_after_peak=int(np.count_nonzero(ta >= t[z.argmax()])),
        ),
    )


def pulse(t, z):
    """Largest fall below 400 m, followed by the next trough and local crest."""
    start = np.searchsorted(t, crossings(t, z, [400])[400][0])
    i = start + np.argmin(np.diff(z[start:]))
    bottom = i + 1 + np.flatnonzero(np.diff(z[i + 1 :]) > 0)[0]
    crest = bottom + np.flatnonzero(np.diff(z[bottom:]) < 0)[0]
    return dict(
        last_before=[t[i], z[i]],
        first_after=[t[i + 1], z[i + 1]],
        trough=[t[bottom], z[bottom]],
        rebound=[t[crest], z[crest]],
        apparent_vertical_m_s=(z[i + 1] - z[i]) / (t[i + 1] - t[i]),
    )


def single(points, level):
    (time,) = points[level]
    return time


def duration(points, top, bottom):
    return single(points, bottom) - single(points, top)


def broken_line(t, z, start, end, omit, guesses, scale=1.0):
    """Continuous local lines with fitted knots. No terminal speed or CdA prior."""
    keep = (t >= start) & (t <= end) & ~((t > omit[0]) & (t <= omit[1]))
    x, y = t[keep], z[keep]
    edges = [start, *guesses, end]
    initial = []
    for a, b in zip(edges[:-1], edges[1:], strict=True):
        inside = (x >= a) & (x <= b)
        initial.append(-np.polyfit(x[inside], y[inside], 1)[0])

    def model(beta, times):
        slopes, knots = np.split(beta[1:], [len(initial)])
        bends = np.maximum(0, times[:, None] - knots)
        return beta[0] - (times - start) * slopes[0] - bends @ np.diff(slopes)

    result = least_squares(
        lambda beta: model(beta, x) - y,
        [y[0], *initial, *guesses],
        loss="soft_l1",
        f_scale=scale,
        ftol=1e-10,
        xtol=1e-10,
    )
    speed, knots = np.split(result.x[1:], [len(initial)])
    if not result.success or np.min(np.diff([start, *knots, end])) < 0.5:
        raise ValueError("Unresolved descent phases")
    return dict(
        window_s=[start, end],
        excluded_after_through_s=omit,
        scale_m=scale,
        init_s=guesses,
        knot_s=knots.tolist(),
        knot_m=model(result.x, knots).tolist(),
        down_m_s=speed.tolist(),
        rmse_m=np.sqrt(np.mean(result.fun**2)),
    )


def transitions(t, z, points, spike):
    # Exploratory segments suggested by inspection. Move the fit boundaries,
    # pulse mask, start guesses and robust loss scale. Also merge early bends.
    a, b = single(points, 400), single(points, 5)
    left, right = spike["last_before"][0], spike["rebound"][0]
    guesses = (68, 70, 74, 77.5)
    variations = [
        (a, b, right, guesses, 1.0),
        (a, b, right, (67, 71, 75, 78), 1.0),
        (60, b, right, guesses, 1.0),
        (a, single(points, 10), right, guesses, 1.0),
        (a, b, right, guesses, 0.25),
        (a, b, right, guesses, 2.0),
        (a, b, 67.0, guesses, 1.0),
        (a, b, right, (68, 74, 78), 1.0),
    ]
    return [
        broken_line(t, z, lo, hi, (left, mask), init, scale)
        for lo, hi, mask, init, scale in variations
    ]


def rolling(t, z, after, before, width):
    """Downward velocity proxy on symmetric windows entirely outside the pulse."""
    x = t[(t >= after + width / 2) & (t <= before - width / 2)]
    v = []
    for center in x:
        mask = np.abs(t - center) <= width / 2 + 1e-9
        v.append(-np.polyfit(t[mask] - center, z[mask], 1)[0])
    return x, np.array(v)


def sustained(x, speed, limit):
    above = np.flatnonzero(speed > limit)
    if not len(above) or above[-1] + 1 >= len(speed):
        raise ValueError("Threshold not bracketed")
    return x[above[-1] + 1]


def equivalent_area(mass, density, g, speed):
    if not all(math.isfinite(q) and q > 0 for q in (mass, density, g, speed)):
        raise ValueError(
            "Expect positive finite mass, density, gravity, relative speed"
        )
    return 2 * mass * g / (density * speed**2)


def window(t, z, points, top, bottom, mass, weather, standard, elevation, nominal):
    a, b = single(points, top), single(points, bottom)
    keep = (t >= a) & (t <= b)
    x, h = t[keep], z[keep]
    x = x - x.mean()
    v, offset = np.polyfit(x, -h, 1)
    # Coarse curvature of the altitude trace only. No accelerometer data here.
    accel = 2 * np.polyfit(x, -h, 2)[0]
    v_sen = theilslopes(-h, x).slope
    rho, isa = [
        np.mean([air.at(elevation + height).density for height in h])
        for air in (weather, standard)
    ]
    g = weather.gravity(elevation + h.mean())
    area = equivalent_area(mass, rho, g, v)
    v_nominal = math.sqrt(2 * mass * g / (rho * nominal))
    return dict(
        agl_m=[top, bottom],
        bounds_s=[a, b],
        samples=len(x),
        down_m_s=v,
        theil_sen_m_s=v_sen,
        endpoint_m_s=(top - bottom) / (b - a),
        halves_m_s=[-np.polyfit(x[j], h[j], 1)[0] for j in (x < 0, x >= 0)],
        rmse_m=np.sqrt(np.mean((h + v * x + offset) ** 2)),
        rho_kg_m3=rho,
        g_m_s2=g,
        nominal_system_m2=nominal,
        cda_m2=area,
        quadratic_down_m_s2=accel,
        cda_with_curvature_m2=area * (1 - accel / g),
        cda_per_mass_m2_kg=area / mass,
        minus_nominal_pct=100 * (area / nominal - 1),
        cda_theil_sen_m2=equivalent_area(mass, rho, g, v_sen),
        cda_builtin_density_m2=equivalent_area(mass, isa, g, v),
        cda_air_up_ms_m2={
            str(w): equivalent_area(mass, rho, g, v + w) for w in (-0.5, 0.5)
        },
        nominal_still_air_m_s=v_nominal,
        air_up_for_nominal_m_s=v_nominal - v,
        mass_for_nominal_kg=mass * nominal / area,
    )


def replay(project):
    p = with_preset(project, "fixed")
    times = np.arange(0.0, p["solver"]["max_time_s"], 0.01)
    flight = integrate_flight(
        p, build_motor(p), retain_samples=False, observation_times=times
    )
    if flight["status"] != "landed" or flight["fixed_fallback"]:
        raise ValueError("Unexpected NDRT replay")
    (event,) = (e for e in flight["events"] if e["event"] == "main_deployment")
    heights = np.asarray(flight["observed_heights_m"])
    return crossings(times, heights, LEVELS), event, (times, heights)


def run(chart=None):
    sources = source_audit()
    project, weather, record, mass = fixture("ndrt")
    t, z, channels = raven()
    if not np.array_equal(record, np.column_stack((t, z))):
        raise ValueError("Different records in descent replay and Raven analysis")
    points = crossings(t, z, LEVELS)
    spike = pulse(t, z)
    fits = transitions(t, z, points, spike)
    limits = {}
    for width in (1.5, 2.0, 2.5):
        x, v = rolling(t, z, spike["rebound"][0], single(points, 5), width)
        limits[str(width)] = {str(q): sustained(x, v, q) for q in (15, 10, 5)}
    body, recovery = project["body"], project["recovery"]
    main = recovery["main"]
    if recovery["main_replace_drogue"] or main["inflation_time_s"]:
        raise ValueError("Baseline recovery assumptions changed")
    body_area = (
        math.pi
        * body["diameter_m"] ** 2
        / 4
        * body["drag_coefficient"]
        * body["drag_scale"]
    )
    primary = recovery["area_m2"] * recovery["drag_coefficient"]
    secondary = main["area_m2"] * main["drag_coefficient"]
    total = primary + secondary + body_area
    atmos = build_models(project).atmosphere
    dry = mass.at(single(points, 400)).mass_kg

    def estimate(heights, times, top, bottom):
        ref = primary + body_area if top >= 400 else total
        return window(
            t,
            heights,
            times,
            top,
            bottom,
            dry,
            weather,
            atmos,
            project["launch"]["altitude_m"],
            ref,
        )

    windows = {}
    for top, bottom in (
        (400, 200),
        (800, 400),
        (600, 250),
        (60, 40),
        (40, 25),
        (35, 25),
        (40, 30),
        (25, 5),
        (25, 10),
        (20, 5),
        (40, 5),
    ):
        windows[f"{top}-{bottom}"] = estimate(z, points, top, bottom)

    # The final reading may include terrain as well as pressure drift. Retain
    # launch AGL as primary and test a different datum separately.
    tail = np.median(z[t >= t[-1] - 2])
    shifted = z - tail
    corrected = crossings(t, shifted, [400, 50, 40, 25, 5])
    datum = dict(
        final_2s_median_m=tail,
        duration_400_50_s=duration(corrected, 400, 50),
        system_cda_m2={
            f"{a}-{b}": estimate(shifted, corrected, a, b)["cda_m2"]
            for a, b in [(40, 25), (25, 5)]
        },
    )

    simulated, deployment, profile = replay(project)
    intervals = {}
    for top, bottom in INTERVALS:
        obs = duration(points, top, bottom)
        pred = duration(simulated, top, bottom)
        intervals[f"{top}-{bottom}"] = dict(
            observed_s=obs, predicted_s=pred, residual_s=pred - obs
        )

    # Descriptive substitutions only. Do not change the project or fit a delay to match timing.
    alternatives = {}
    # Transfer elapsed time from the observed threshold, never absolute clock time.
    reference = single(points, main["deploy_altitude_m"])
    for name, change in [
        ("team_600ft_same_lag", dict(deploy_altitude_m=182.88)),
        (
            "area_from_40_25",
            dict(
                area_m2=(windows["40-25"]["cda_m2"] - body_area - primary)
                / main["drag_coefficient"]
            ),
        ),
        ("first_bend", dict(delay_s=fits[0]["knot_s"][0] - reference)),
        ("merged_bend", dict(delay_s=fits[-1]["knot_s"][0] - reference)),
    ]:
        modified = deepcopy(project)
        modified["recovery"]["main"].update(change)
        alt, event, _ = replay(modified)
        alternatives[name] = dict(
            change=change,
            main_event_m=event["altitude_m"],
            duration_400_50_s=duration(alt, 400, 50),
            residual_167_80_s=duration(alt, 167.64, 80) - duration(points, 167.64, 80),
            residual_80_50_s=duration(alt, 80, 50) - duration(points, 80, 50),
            residual_400_50_s=duration(alt, 400, 50) - duration(points, 400, 50),
        )
    report = dict(
        kind="Retrospective NDRT 2020. Event proxies and apparent whole-system CdA only.",
        sources=sources,
        channels=channels,
        peak_first_s=t[z.argmax()],
        zero_agl_s=single(crossings(t, z, [0]), 0),
        observed_crossings_s=points,
        pulse=spike,
        transition_fits=fits,
        sustained_below_m_s_by_width_s=limits,
        actual_ejection_s=None,
        actual_full_open_s=None,
        assumed_mass_kg=dry,
        drogue_m2=primary,
        body_m2=body_area,
        main_m2=secondary,
        dual_system_m2=total,
        main_if_baseline_drogue_body_m2=windows["40-25"]["cda_m2"]
        - primary
        - body_area,
        main_if_measured_background_m2=windows["40-25"]["cda_m2"]
        - windows["400-200"]["cda_m2"],
        alternate_datum=datum,
        windows=windows,
        simulated_main=deployment,
        simulated_crossings_s=simulated,
        modeled_lag_s=main["delay_s"],
        intervals=intervals,
        alternatives=alternatives,
    )
    if chart:
        plot(chart, t, z, profile, report)
    return report


def plot(path, t, z, profile, report):
    """Plot raw height, including both 100 m crossings, and pulse-free local slopes."""
    from matplotlib import rc_context
    from rocket.report import _figure_class

    ink, gray, teal, rust, blue = "#122f44", "#476175", "#006e66", "#bd4c18", "#305aab"
    fig = _figure_class()(figsize=(11.6, 7.65), facecolor="white")
    fig.subplots_adjust(left=0.085, right=0.975, bottom=0.13, top=0.84, hspace=0.16)
    height, speed = fig.subplots(
        2, 1, sharex=True, gridspec_kw={"height_ratios": [1.27, 1]}
    )
    fig.text(
        0.045,
        0.934,
        "NDRT 2020   |   高度在 65.4 秒突跳，主要减速出现在 68–70 秒",
        fontsize=17,
        color=ink,
        weight="bold",
    )
    fig.text(
        0.045,
        0.889,
        "Raven 1 高度计时间轴    ·    仿真按下降至 167.64 m 对齐    ·    阴影表示分段拟合的主要减速区间",
        fontsize=10.5,
        color=gray,
    )
    points, predicted = report["observed_crossings_s"], report["simulated_crossings_s"]
    knots = report["transition_fits"][0]["knot_s"]
    spike = report["pulse"]
    end = single(points, 5)
    for ax in (height, speed):
        ax.set(xlim=(62.5, 84.5), xticks=np.arange(63, 85, 2))
        ax.set_axisbelow(True)
        ax.grid(axis="y", color="#dfe7ec", linewidth=0.8)
        ax.axvspan(*knots[:2], color="#fbead7", lw=0, zorder=-1)
        ax.axvline(spike["first_after"][0], ls=":", color=gray, lw=1.1)
        ax.spines[:].set_visible(False)
        ax.tick_params(length=0, pad=6, colors=gray)
    st, sz = profile
    shifted = st - single(predicted, 167.64) + single(points, 167.64)
    visible = (shifted >= 62.45) & (shifted <= 84.55)
    height.plot(
        shifted[visible], sz[visible], "--", lw=2, color=rust, label="内置双伞模型"
    )
    visible = (t >= 62.45) & (t <= 84.55)
    height.plot(t[visible], z[visible], lw=1.8, color=teal, label="原始高度计")
    height.set(ylim=(0, 230), yticks=[0, 50, 100, 150, 200])
    height.set_ylabel("离地高度（m）", color=ink, labelpad=8)
    height.legend(loc="upper right", ncol=2, labelcolor=ink, frameon=False)
    height.annotate(
        "65.4 s   高度突跳",
        xy=spike["first_after"],
        xytext=(62.8, 56),
        color=gray,
        fontsize=10,
        arrowprops=dict(arrowstyle="-", color=gray),
    )
    height.text(
        np.mean(knots[:2]), 194, "约 68–70 s", ha="center", color="#905200", fontsize=10
    )
    height.annotate(
        "模型在约 140 m 已计入全部主伞阻力",
        xy=(
            single(points, 167.64) + report["modeled_lag_s"],
            report["simulated_main"]["altitude_m"],
        ),
        xytext=(71.0, 159),
        fontsize=10,
        color=rust,
        arrowprops=dict(arrowstyle="-", color=rust),
    )
    height.scatter([single(points, 50)], [50], color=teal, s=24, zorder=3)
    height.text(
        single(points, 50) + 0.2,
        51,
        "50 m 计时终点",
        color=teal,
        fontsize=10,
        va="bottom",
    )
    for left, right in [
        (single(points, 400), spike["last_before"][0]),
        (spike["rebound"][0], end),
    ]:
        x, v = rolling(t, z, left, right, 2.0)
        speed.plot(x, v, color=teal, lw=2)
    speed.set(ylim=(0, 28), yticks=[0, 5, 10, 15, 20, 25])
    speed.set_ylabel("下降速度（m/s）", color=ink, labelpad=8)
    speed.set_xlabel("记录时间（s）", labelpad=9, color=ink)
    speed.text(62.8, 13, "跨突跳的窗口\n不估算降速", color=gray, fontsize=10)
    speed.text(70.2, 21.8, "2 秒滑窗拟合降速", color=teal, fontsize=10)
    speed.fill_between([74.7, 84.5], 9, 27.9, color="white", zorder=1.8)
    for column, label in [(75.1, "高度区间"), (77.7, "降速"), (80.75, "系统表观 CdA")]:
        speed.text(column, 25, label, color=gray, fontsize=10)
    for i, key in enumerate(("40-25", "25-5")):
        row = report["windows"][key]
        y = row["down_m_s"]
        color = (blue, ink)[i]
        speed.plot(row["bounds_s"], [y, y], lw=3.0, color=color, solid_capstyle="butt")
        speed.text(
            75.1, 20.4 - i * 4.4, key.replace("-", "–") + " m", color=color, fontsize=10
        )
        speed.text(77.7, 20.4 - i * 4.4, f"{y:.2f} m/s", color=color, fontsize=10)
        speed.text(
            80.75, 20.4 - i * 4.4, f"{row['cda_m2']:.2f} m²", color=color, fontsize=10
        )
    speed.text(
        75.1,
        10.6,
        f"模型中的双伞和箭体合计 {report['dual_system_m2']:.2f} m²",
        fontsize=10,
        color=gray,
    )
    fig.text(
        0.045,
        0.026,
        "轴向加速度只记录到 4.546 s。高度拟合无法确认主伞弹出或完全张开时刻。表观 CdA 按 20.846 kg 和静止空气估计。",
        fontsize=9.5,
        color=gray,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    with rc_context({"svg.fonttype": "none", "svg.hashsalt": "ndrt-raven1"}):
        fig.savefig(
            path, dpi=160, metadata={"Date": None} if path.suffix == ".svg" else {}
        )
    if path.suffix == ".svg":
        lines = path.read_text(encoding="utf-8").splitlines()
        path.write_text(
            "".join(line.rstrip() + "\n" for line in lines), encoding="utf-8"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--plot", type=Path)
    args = parser.parse_args()
    write_json(args.output, run(args.plot))
