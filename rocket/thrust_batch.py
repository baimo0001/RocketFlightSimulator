"""Paired empirical impulse/duration dispersion from independently recorded HX711 tests."""

from copy import deepcopy
import csv
from html import escape
import json
import math
from pathlib import Path
from statistics import mean, stdev

import numpy as np

from .mass import MassModel
from .motor import build_motor, trapezoid
from .project import ProjectError, without_source_fields
from .spatial import simulate_spatial
from .thrust_import import read_hx711_curve


def number(value, name):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ProjectError(f"{name} 需要有限数值")
    return value


def read_batch(path):
    path = Path(path)
    doc = json.loads(path.read_text(encoding="utf-8-sig"))
    if (
        not isinstance(doc, dict)
        or not isinstance(doc.get("batch"), str)
        or not doc["batch"].strip()
    ):
        raise ProjectError("请在清单中填写批号 batch")
    tests = doc.get("tests")
    if not isinstance(tests, list) or len(tests) < 3:
        raise ProjectError("同批至少需要三次独立试车")
    masses = doc.get("launch_mass_kg")
    if (
        not isinstance(masses, list)
        or not masses
        or any(number(x, "起飞质量") <= 0 for x in masses)
    ):
        raise ProjectError("launch_mass_kg 须填写实称起飞质量列表，单位 kg")
    records, curves, seen = [], [], set()
    for row in tests:
        if not isinstance(row, dict) or row.get("batch", doc["batch"]) != doc["batch"]:
            raise ProjectError("不能合并不同批次的试车")
        for k in ("file", "calibration"):
            if not isinstance(row.get(k), str) or not row[k].strip():
                raise ProjectError("每次试车均需文件名和标定记录")
        before, after, temp = [
            number(row.get(k), k) for k in ("before_kg", "after_kg", "temperature_c")
        ]
        if not before > after > 0 or temp <= -273.15:
            raise ProjectError("请核对试车前后质量和温度")
        file = (path.parent / row["file"]).resolve()
        if not file.is_relative_to(path.parent.resolve()):
            raise ProjectError("试车 CSV 必须在清单目录内")
        imported = read_hx711_curve(
            file,
            **{
                k: row[k]
                for k in (
                    "segment",
                    "force_column",
                    "zero_force_n",
                    "threshold_n",
                    "start_time_s",
                    "end_time_s",
                )
                if k in row
            },
        )
        source = imported["measurement"]
        key = (source["source_sha256"], source["segment"])
        if key in seen:
            raise ProjectError("同一份记录的同一采集段不能重复计数")
        seen.add(key)
        t, f = np.asarray(imported["curve"]).T
        duration = float(t[-1])
        impulse = float(trapezoid(f, t))
        if not (math.isfinite(impulse) and impulse > 0):
            raise ProjectError("总冲必须为正且有限")
        curves.append((t / duration, f * duration))
        records.append(
            dict(
                before_kg=before,
                after_kg=after,
                temperature_c=temp,
                calibration=row["calibration"],
                impulse_ns=impulse,
                duration_s=duration,
                source={k: v for k, v in source.items() if k != "raw_samples"},
            )
        )
    stats = {}
    for key in ("impulse_ns", "duration_s"):
        values = [r[key] for r in records]
        stats[key] = dict(
            mean=mean(values),
            sd=stdev(values),
            cv_pct=100 * stdev(values) / mean(values),
        )
    # Union of normalized piecewise-linear knots preserves the mean impulse.
    grid = np.unique(np.round(np.concatenate([x for x, _ in curves]), 12))
    duration = stats["duration_s"]["mean"]
    force = sum(np.interp(grid, x, y) for x, y in curves) / (len(curves) * duration)
    curve = np.column_stack((grid * duration, force)).tolist()
    if not math.isclose(
        float(trapezoid(force, grid * duration)),
        stats["impulse_ns"]["mean"],
        rel_tol=1.0e-8,
    ):
        raise ProjectError("平均曲线总冲校验失败")
    return dict(
        batch=doc["batch"],
        synthetic=doc.get("synthetic") is True,
        launch_mass_kg=masses,
        tests=records,
        stats=stats,
        curve=curve,
    )


def predict_batch(project, path):
    if "boosters" in project or project["attitude"]["physics"] == "legacy16":
        raise ProjectError("批次散布需要单级标准或兼容模型工程")
    batch = read_batch(path)
    p = deepcopy(without_source_fields(project))
    p.pop("flight_calibration", None)
    m = p["motor"]
    m.pop("measurement", None)
    m.update(mode="curve", curve=batch["curve"])
    motor = build_motor(p)
    wet = MassModel(p, motor).at(0.0).mass_kg
    diameter = p["body"]["powered_base_diameter_m"]
    choices = (
        {"specified": diameter}
        if diameter
        else {"unknown": 0.0, "case_proxy": m["diameter_m"]}
    )
    scenarios = []
    for key, d in choices.items():
        p["body"]["powered_base_diameter_m"] = d
        motor = build_motor(p)
        trials = []
        for i, row in enumerate(batch["tests"]):
            for mass in batch["launch_mass_kg"]:
                env = dict(
                    thrust_factor=row["impulse_ns"] / motor.total_impulse_ns,
                    burn_time_factor=row["duration_s"] / motor.duration,
                    mass_factor=mass / wet,
                )
                if (
                    not 0.01 <= env["mass_factor"] <= 5
                    or not 0.01 <= env["thrust_factor"] <= 5
                ):
                    raise ProjectError("实称质量或总冲倍率超出散布范围，请核对单位")
                f = simulate_spatial(p, motor, env)
                trials.append(
                    dict(
                        test=i + 1,
                        launch_mass_kg=mass,
                        **env,
                        status=f["status"],
                        peak_m=f.get("apogee_m"),
                        valid=f["status"] == "landed"
                        and f["assessment"]["model_valid"]
                        and f["valid_subsonic"]
                        and f.get("apogee_m") is not None,
                        flags=f["assessment"]["model_flags"]
                        + f["assessment"]["scope_flags"],
                    )
                )
        peaks = [r["peak_m"] for r in trials if r["valid"]]
        interval = None
        if len(peaks) == len(trials):
            interval = np.quantile(
                peaks, [0.05, 0.5, 0.95], method="inverted_cdf"
            ).tolist()
        scenarios.append(
            dict(name=key, diameter_m=d, trials=trials, peak_p05_p50_p95_m=interval)
        )
    return dict(batch, project_mass_kg=wet, scenarios=scenarios)


def _curve_svg(curve):
    """Draw the mean curve with extrema preserved in each time bin."""
    t, force = np.asarray(curve).T
    peak = max(force)
    indices = np.arange(len(t))
    if len(t) > 2400:
        bins = np.floor(1000 * t / t[-1]).astype(int)
        groups = np.split(indices, np.flatnonzero(np.diff(bins)) + 1)
        indices = sorted(
            {0, len(t) - 1}
            | {int(g[fn(force[g])]) for g in groups for fn in (np.argmin, np.argmax)}
        )
    points = " ".join(
        f"{69 + 650 * t[i] / t[-1]:.2f},{207 - 168 * force[i] / peak:.2f}"
        for i in indices
    )
    svg = [
        '<svg viewBox="0 0 760 257" role="img" aria-label="按平均时长绘制的平均推力曲线" style="width:100%;font:15px system-ui;fill:#233645">',
        '<text x="69" y="19">平均推力 / N</text><text x="719" y="252" text-anchor="end">时间 / s</text>',
    ]
    for i in range(5):
        y = 207 - 42 * i
        svg.extend(
            [
                f'<path d="M69 {y}h650" stroke="#d5ddde"/>',
                f'<text x="61" y="{y + 5}" text-anchor="end">{peak * i / 4:.4g}</text>',
                f'<text x="{69 + 162.5 * i}" y="229" text-anchor="middle">{t[-1] * i / 4:.4g}</text>',
            ]
        )
    svg.append(
        f'<polyline points="{points}" fill="none" stroke="#00736a" stroke-width="3" stroke-linejoin="round"/></svg>'
    )
    return "".join(svg)


def export_batch(data, folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    if any(folder.iterdir()):
        raise ProjectError("请用空目录导出批次报告")
    with (folder / "batch.json").open("x", encoding="utf8") as out:
        json.dump(data, out, ensure_ascii=False, indent=2, allow_nan=False)
    with (folder / "mean_curve.csv").open("x", encoding="utf-8-sig", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(["time_s", "thrust_N"])
        writer.writerows(data["curve"])
    labels = {"specified": "工程指定", "unknown": "未知取零", "case_proxy": "壳径代理"}
    heading = "合成练习 · " if data["synthetic"] else ""
    html = [
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>批次散布</title><style>body{max-width:870px;margin:2% auto;padding:1em;font:16px/1.7 system-ui;color:#193440}td,th{padding:.45em;border-bottom:1px solid #ccd8d6;vertical-align:top;text-align:left}table{border-collapse:collapse;width:100%}th{background:#edf5f3}div{overflow:auto}a{color:#00635e}small{display:block;max-width:26em;overflow-wrap:anywhere}h1{font-size:1.65em}h2{font-size:1.3em;margin-top:1.5em}td{font-variant-numeric:tabular-nums}h1,p{overflow-wrap:anywhere}</style>',
        f"<h1>{heading}试车批次 {escape(data['batch'])}</h1>",
        f"<p>同批 {len(data['tests'])} 次试车，{len(data['launch_mass_kg'])} 个起飞质量输入。保留每次的总冲与燃时配对，逐一交叉计算实称质量。</p>",
    ]
    for k, label in [("impulse_ns", "总冲 / N·s"), ("duration_s", "曲线时长 / s")]:
        r = data["stats"][k]
        html.append(
            f"<p>{label}　均值 {r['mean']:.5g}，样本标准差 {r['sd']:.4g}，变异系数 {r['cv_pct']:.2f}%</p>"
        )
    html.append(
        "<h2>峰高预测区间</h2><div><table><tr><th>动力段等效喷流直径</th><th>P5 / m</th><th>中位 / m</th><th>P95 / m</th></tr>"
    )
    for s in data["scenarios"]:
        values = s["peak_p05_p50_p95_m"]
        cells = (
            "".join(f"<td>{x:.2f}</td>" for x in values)
            if values
            else '<td colspan="3">存在无效工况，不给区间</td>'
        )
        html.append(
            f"<tr><td>{labels[s['name']]} {s['diameter_m'] * 1000:g} mm</td>{cells}</tr>"
        )
    html.append(
        "</table></div><p>经验分位数只覆盖本批动力与质量输入。小样本区间不保证未来覆盖率。壳径只作敏感性对照，恒定阻力模型下两行结果可能一致。</p>"
    )
    html.append("<h2>批次平均曲线</h2>" + _curve_svg(data["curve"]))
    html.append(
        "<p>平均曲线保留批次平均总冲。图中密集采样只显示各时间小段的极值。"
        '<a href="mean_curve.csv">下载完整曲线 CSV</a></p>'
    )
    masses = "、".join(f"{v * 1000:.5g}" for v in data["launch_mass_kg"])
    html.append(
        f"<h2>逐次记录</h2><p>工程起飞质量 {1000 * data['project_mass_kg']:.5g} g，输入质量 {masses} g。试车前后质量、温度和标定仅作记录。</p>"
    )
    html.append(
        "<div><table><tr><th>文件、采集段与标定</th><th>试车前后 / g</th><th>温度 / ℃</th><th>总冲 / N·s</th><th>时长 / s</th></tr>"
    )
    for r in data["tests"]:
        src = r["source"]
        html.append(
            f"<tr><td><small>{escape(src['source_name'])} · {escape(src['segment'])}<br>{escape(r['calibration'])}</small></td>"
            f"<td>{r['before_kg'] * 1000:.5g} → {r['after_kg'] * 1000:.5g}</td>"
            f"<td>{r['temperature_c']:g}</td><td>{r['impulse_ns']:.5g}</td><td>{r['duration_s']:.5g}</td></tr>"
        )
    html.append(
        '</table></div><p><a href="batch.json">查看全部输入、倍率和逐例结果 JSON</a></p></html>'
    )
    with (folder / "report.html").open("x", encoding="utf8") as out:
        out.write("\n".join(html))
    return folder
