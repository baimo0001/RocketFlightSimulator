"""Offline structural checks only. No file upload or approval of field evidence."""

import json
import math
from pathlib import Path

from jsonschema import Draft202012Validator

from .project import ProjectError

SCHEMA = Path(__file__).with_name("assets") / "flight-card.schema.json"


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ProjectError(f"数据卡存在重复字段 {key}")
        result[key] = value
    return result


def _finite(number):
    if not math.isfinite(float(number)):
        raise ProjectError("数据卡中的数值必须有限")
    return float(number)


def read_card(path):
    card = json.loads(
        Path(path).read_text(encoding="utf-8-sig"),
        object_pairs_hook=_unique,
        parse_constant=_finite,
        parse_float=_finite,
        parse_int=_finite,
    )
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    error = next(Draft202012Validator(schema).iter_errors(card), None)
    if error:
        raise ProjectError(f"数据卡 {error.json_path} 校验失败，{error.message}")
    if card.get("burnout_mass_kg", 0.0) > card["launch_mass_kg"]:
        raise ProjectError("燃尽质量不能超过起飞质量")
    for key, field in (("wind", "height_m"), ("samples", "time_s")):
        rows = card.get(key, [])
        if any(a[field] >= b[field] for a, b in zip(rows, rows[1:], strict=False)):
            raise ProjectError(f"{key}.{field} 须严格递增")
    return card


def check_card(path):
    card = read_card(path)
    return dict(
        valid=True,
        tier=card["tier"],
        wind_levels=len(card.get("wind", [])),
        samples=len(card.get("samples", [])),
        landing=card.get("landing", {}).get("confirmation"),
        note="只核对字段与数值，未核实来源、授权、脱敏或实飞质量。",
    )
