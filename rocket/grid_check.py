"""Independent half-step and LSODA checks on the actual fixed-grid trial inputs."""

import logging
import math

import numpy as np

from .model_sensitivity import product_flight
from .numerics import AUDIT_LSODA, tight_lsoda

BLOCK = 100
REFERENCE_BLOCK = 500
METHOD = "fixed-DOP853"
LOG = logging.getLogger(__name__)


def selected(config, index):
    """One 1-based trial per block, independent of flight draws and worker order."""
    block, offset = divmod(index - 1, BLOCK)
    length = min(BLOCK, config["trials"] - block * BLOCK)
    rng = np.random.Generator(np.random.PCG64([config["seed"], block, 24151]))
    return offset == int(rng.integers(length))


def reference_selected(config, index):
    """Sample only complete planned blocks, independent of the h/2 stream."""
    block, offset = divmod(index - 1, REFERENCE_BLOCK)
    if block < 0 or (block + 1) * REFERENCE_BLOCK > config["trials"]:
        return False
    rng = np.random.Generator(np.random.PCG64([config["seed"], block, 24152]))
    return offset == int(rng.integers(REFERENCE_BLOCK))


def _fixed(flight):
    return (
        flight["calc_path"] == "compiled"
        and flight["solver_id"] == METHOD
        and not flight["fixed_fallback"]
    )


def compare(a, b, *, reference=False):
    expected = "LSODA" if reference else METHOD
    if (
        b["solver_id"] != expected
        or b["calc_path"] != "compiled"
        or b["fixed_fallback"]
    ):
        return dict(status="warning", reason="solver_changed")
    if b["status"] != "landed":
        return dict(
            status="warning",
            reason=("reference_" if reference else "refined_") + b["status"],
        )
    distance = 1000 * math.hypot(a["east_m"] - b["east_m"], a["north_m"] - b["north_m"])
    height = 1000 * abs(a["summary"]["apogee_m"] - b["summary"]["apogee_m"])
    events = [e["event"] for e in a["events"]] == [e["event"] for e in b["events"]]
    dt = None
    if events and a["events"]:
        times = [
            1000 * abs(x["time_s"] - y["time_s"])
            for x, y in zip(a["events"], b["events"], strict=True)
        ]
        if all(map(math.isfinite, times)):
            dt = max(times)
    if not (math.isfinite(distance) and math.isfinite(height)):
        return dict(status="incomplete", reason="nonfinite")
    differences = [
        name
        for name, ok in (
            ("horizontal", distance < 1.0),
            ("apogee", height <= 1.0),
            ("event_order", events),
            ("event_time", not events or dt is not None and dt <= 1.0),
        )
        if not ok
    ]
    return dict(
        status="warning" if differences else "ok",
        reason=",".join(differences) or None,
        horizontal_mm=distance,
        apogee_mm=height,
        event_ms=dt,
        events_match=events,
    )


def check_trial(project, motor, env, nominal, cancel, *, reference=False):
    """Never replace a primary result or resample a profile after an advisory failure."""
    if nominal["fixed_fallback"]:
        return dict(status="fallback", reason="LSODA")
    if nominal["status"] != "landed" or not _fixed(nominal):
        return dict(status="incomplete", reason="primary_" + nominal["status"])
    try:
        if reference:
            project = tight_lsoda(project)
            env = {
                k: v for k, v in env.items() if k not in ("fixed_mesh", "mesh_refine")
            }
        else:
            env = dict(env, fixed_mesh=True, mesh_refine=2)
        refined = product_flight(
            project,
            motor,
            env,
            cancel,
            None,
            False,
            retain_samples=False,
        )
        return compare(nominal, refined, reference=reference)
    except Exception as error:
        if cancel is not None and cancel.is_set():
            raise
        LOG.exception("Fixed-grid %s check failed", "LSODA" if reference else "h/2")
        return dict(status="incomplete", reason=type(error).__name__)


class GridChecks:
    """Keep only sample records, including when the caller streams all trials to JSONL."""

    def __init__(self, *, reference=False):
        self.reference = reference
        self.key = "reference_check" if reference else "grid_check"
        self.samples = []
        self.fixed = self.fallback = 0

    def add(self, row):
        self.fixed += int(row.get("solver_id") == METHOD)
        self.fallback += int(bool(row.get("fixed_fallback")))
        if self.key in row:
            self.samples.append((row["index"], row[self.key]))

    def summary(self):
        def indices(status):
            return [i for i, r in self.samples if r["status"] == status]

        distances = [
            (r["horizontal_mm"], i) for i, r in self.samples if "horizontal_mm" in r
        ]
        worst, index = max(distances, default=(None, None))
        warnings = indices("warning")
        incomplete = indices("incomplete")
        fallback = indices("fallback")
        if warnings:
            state = "warning"
        elif incomplete or (
            self.fixed and not distances and (self.samples or not self.reference)
        ):
            state = "incomplete"
        elif distances:
            state = "ok"
        else:
            state = "unassessed"
        return dict(
            status=state,
            block_size=REFERENCE_BLOCK if self.reference else BLOCK,
            **(
                {"solver": "LSODA", "preset": "tight", "settings": dict(AUDIT_LSODA)}
                if self.reference
                else {"refine": 2}
            ),
            horizontal_limit_mm=1.0,
            fixed_trials=self.fixed,
            fallback_trials=self.fallback,
            sampled=len(self.samples),
            compared=len(distances),
            max_horizontal_mm=worst,
            worst_index=index,
            max_apogee_mm=max(
                (r["apogee_mm"] for _, r in self.samples if "apogee_mm" in r),
                default=None,
            ),
            max_event_ms=max(
                (
                    r["event_ms"]
                    for _, r in self.samples
                    if r.get("event_ms") is not None
                ),
                default=None,
            ),
            warning_indices=warnings,
            incomplete_indices=incomplete,
            fallback_indices=fallback,
        )


def message(s):
    reference = s.get("solver") == "LSODA"
    label = "固定网格 LSODA 参考抽检" if reference else "固定网格 h/2 自检"
    title = {
        "ok": "抽查未超限",
        "warning": "警告",
        "incomplete": "抽查不完整",
        "unassessed": "未评估",
    }[s["status"]]
    text = (
        f"{label} · {title} · 已比较 {s['compared']}/{s['sampled']} 次"
        f" · 主计算使用固定网格 {s['fixed_trials']} 次，回退 {s['fallback_trials']} 次"
    )
    if s["compared"]:
        text += f"。抽查最大水平差 {s['max_horizontal_mm']:.5g} mm（第 {s['worst_index']} 次，要求小于 1 mm）"
        text += f"，最高点最大差 {s['max_apogee_mm']:.4g} mm"
        if s["max_event_ms"] is not None:
            text += f"，同序事件最大时差 {s['max_event_ms']:.4g} ms"
    for key, label in (
        ("warning_indices", "超限或状态变化"),
        ("incomplete_indices", "未完成比较"),
    ):
        items = s[key]
        if items:
            text += f"。{label} {len(items)} 次，首例为第 {items[0]} 次"
    if reference and not s["sampled"]:
        text += "。每个完整的 500 次计划区块抽查一次，已返回的结果中没有抽中项"
    if s["status"] in ("warning", "incomplete"):
        text += "。建议用参考档复核"
    return text + "。保留原计算结果，抽查差值不能作为整批误差上限。"
