"""Freeze dispersion forecasts before seeing cards, then score relative GPS endpoints offline."""

import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
import io
import json
import math
from pathlib import Path
from statistics import median

import numpy as np

from rocket.dispersion_stats import (
    ellipse_coverage,
    landing_population,
    numerical_landings,
)
from rocket.flight_card import read_card
from tools.research.flight_score import unique
from tools.research.flight_seal import sha

HEADER = ["record_id", "configuration_id", "result_file"]


def new_json(path, doc):
    payload = (
        json.dumps(doc, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    ).encode()
    with path.open("xb") as stream:
        stream.write(payload)
    return sha(payload)


def prediction(raw):
    report = json.loads(raw, object_pairs_hook=unique)
    rows, config = report["trials"], report["config"]
    if (
        not rows
        or report["cancelled"]
        or len(rows) != report["completed"]
        or len(rows) != report["requested"]
        or config["trials"] != len(rows)
        or any(r["index"] != i for i, r in enumerate(rows, 1))
    ):
        raise ValueError("请使用固定次数、完整且按序的散布 result.json")
    landed = numerical_landings(rows)
    if (
        len(landed) != len(rows)
        or any(
            type(r[k]) not in (float, int) or not math.isfinite(r[k])
            for r in landed
            for k in ("east_m", "north_m", "apogee_m")
        )
        or any(r["apogee_m"] <= 0 for r in landed)
    ):
        raise ValueError("存在缺失、截断、失败或无效数值，无法封存完整预测")
    ellipse = landing_population(landed, config)["ellipse"]
    return dict(
        result_sha256=sha(raw),
        version=report["version"],
        seed=config["seed"],
        trials=len(rows),
        in_scope=sum(bool(r["valid"]) for r in rows),
        solver_counts=Counter(r["solver_id"] for r in rows),
        fallbacks=sum(bool(r["fixed_fallback"]) for r in rows),
        apogee_m=median(r["apogee_m"] for r in rows),
        east_m=median(r["east_m"] for r in rows),
        north_m=median(r["north_m"] for r in rows),
        ellipse=ellipse if ellipse and ellipse["predictive"] else None,
    )


def seal(roster, output):
    """Read only the CSV and referenced forecasts. Never scan for observations."""
    raw = roster.read_bytes()
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""))
    if reader.fieldnames != HEADER:
        raise ValueError("登记表只接受匿名飞行编号、构型和散布文件")
    forecasts = {}
    for row in reader:
        if None in row or not all(s and s.strip() == s for s in row.values()):
            raise ValueError(f"第 {reader.line_num} 行缺项或多列")
        key = row["record_id"]
        if key in forecasts:
            raise ValueError("飞行编号重复")
        path = (roster.parent / row["result_file"]).resolve()
        if not path.is_relative_to(roster.parent.resolve()):
            raise ValueError("预测文件须位于登记目录内")
        forecasts[key] = dict(
            configuration_id=row["configuration_id"], **prediction(path.read_bytes())
        )
    if not forecasts:
        raise ValueError("登记为空")
    return new_json(
        output,
        dict(
            kind="gps-forecast-v1",
            roster_sha256=sha(raw),
            created_utc=datetime.now(timezone.utc).isoformat(),
            forecasts=forecasts,
        ),
    )


def difference(p, card):
    group = p["configuration_id"]
    if card.get("configuration_id") != group or card.get("role") != "validation":
        raise ValueError("构型不符或数据卡未标记为独立检验")
    result = dict(
        configuration_id=group,
        observed_apogee_m=card["apogee_m"],
        predicted_apogee_m=p["apogee_m"],
        signed_apogee_pct=100 * (p["apogee_m"] / card["apogee_m"] - 1),
    )
    landing = card.get("landing", {})
    confirmation = landing.get("confirmation", "missing")
    if confirmation != "gps":
        return dict(result, landing=confirmation)
    east, north = landing["east_m"], landing["north_m"]
    de, dn = p["east_m"] - east, p["north_m"] - north
    inside = ellipse_coverage(p["ellipse"], np.array([[east, north]]))
    return dict(
        result,
        landing="gps",
        east_error_m=de,
        north_error_m=dn,
        horizontal_m=math.hypot(de, dn),
        uncertainty_m=landing.get("uncertainty_m"),
        inside95=None if inside is None else bool(inside),
    )


def score(lock, receipt, cards):
    raw = lock.read_bytes()
    if sha(raw) != receipt:
        raise ValueError("预测封存单与独立保存的指纹不符")
    doc = json.loads(raw, object_pairs_hook=unique)
    if doc["kind"] != "gps-forecast-v1" or not doc["forecasts"]:
        raise ValueError("预测封存单无效")
    if not cards.is_dir():
        raise ValueError("找不到揭盲数据卡目录")
    forecasts, records = doc["forecasts"], {}
    for path in sorted(cards.glob("*.json")):
        card = read_card(path)
        key = card.get("record_id")
        if key not in forecasts or key in records:
            raise ValueError("未登记、缺失或重复的飞行编号")
        records[key] = difference(forecasts[key], card)
    errors = [abs(r["signed_apogee_pct"]) for r in records.values()]
    for key, p in forecasts.items():
        records.setdefault(
            key, dict(configuration_id=p["configuration_id"], landing="missing_card")
        )
    gps = [r for r in records.values() if r["landing"] == "gps"]
    covered = [r["inside95"] for r in gps if r["inside95"] is not None]
    return dict(
        receipt=receipt,
        registered=len(forecasts),
        cards=len(errors),
        apogee_median_abs_pct=median(errors) if errors else None,
        landing_counts=Counter(r["landing"] for r in records.values()),
        gps_by_configuration=Counter(r["configuration_id"] for r in gps),
        gps_n=len(gps),
        horizontal_median_m=median(r["horizontal_m"] for r in gps) if gps else None,
        coverage_n=len(covered),
        coverage95=sum(covered) / len(covered) if covered else None,
        note="按飞行逐次统计，缺项单列。盲法、来源、输入质量和 GPS 确认仍需独立核验。",
        records=records,
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    freeze = sub.add_parser("seal")
    freeze.add_argument("roster", type=Path)
    freeze.add_argument("output", type=Path)
    check = sub.add_parser("score")
    check.add_argument("lock", type=Path)
    check.add_argument("cards", type=Path)
    check.add_argument("output", type=Path)
    check.add_argument("--receipt", required=True)
    args = cli.parse_args()
    try:
        if args.action == "seal":
            print(seal(args.roster, args.output))
        else:
            report = score(args.lock, args.receipt, args.cards)
            new_json(args.output, report)
            print(
                json.dumps(
                    {k: v for k, v in report.items() if k != "records"},
                    ensure_ascii=False,
                )
            )
    except (ValueError, KeyError, TypeError, OSError, csv.Error) as exc:
        cli.error(str(exc))
