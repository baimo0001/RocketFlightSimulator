"""Offline integrity receipts for draft flight inputs and predictions. No observations."""

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
import math
from pathlib import Path
import platform
import re
import subprocess
from statistics import median

import numpy
import scipy

from rocket import __version__
from tools.research.flight_registry import inspect_roster
from tools.research.flight_score import unique

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = ROOT / "examples/flight_registry"
PROTOCOL = ROOT / "docs/FLIGHT_PREREGISTRATION.md"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def table(name, raw, key):
    headers = (
        (TEMPLATES / name).read_text(encoding="utf-8-sig").splitlines()[0].split(",")
    )
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""))
    if reader.fieldnames != headers:
        raise ValueError(name + " 表头不符，只能使用预测前的输入列")
    entries = {}
    for r in reader:
        if (
            None in r
            or not all(x and x.strip() == x for x in r.values())
            or r[key] in entries
        ):
            raise ValueError(f"{name} 第 {reader.line_num} 行缺项、重复或有多余字段")
        entries[r[key]] = r
    return entries


def reported(folder, predictions=False):
    """Read only allowlisted paths. Match each digest to the bytes used for this receipt."""
    files = {}

    def read(name):
        path = folder / name
        if (
            path.is_symlink()
            or not path.is_file()
            or not path.resolve().is_relative_to(folder.resolve())
        ):
            raise ValueError(name + " 缺少本地普通文件")
        data = path.read_bytes()
        if not data:
            raise ValueError(name + " 为空")
        files[name] = sha(data)
        return data

    def series(name, role):
        values = json.loads(read(name), object_pairs_hook=unique)
        if (
            not isinstance(values, dict)
            or set(values) != {r["record_id"] for r in manifest if r["role"] == role}
            or not all(
                type(v) in (int, float) and math.isfinite(v) and v > 0
                for v in values.values()
            )
        ):
            raise ValueError(name + " 需要完整的对应角色编号和正有限数值")
        return values

    def attachment(key):
        if not re.fullmatch("[0-9a-f]{64}", key):
            raise ValueError("请使用 64 位小写 SHA-256")
        name = "raw/" + key
        if name not in files:
            read(name)
        if files[name] != key:
            raise ValueError("原始文件指纹不符 " + key)

    report, manifest = inspect_roster(read("registration.csv"))
    if not report["complete"]:
        raise ValueError(f"还缺 {report['missing']} 条登记，无法封存")
    if json.loads(read("manifest.json"), object_pairs_hook=unique) != manifest:
        raise ValueError("角色清单与登记表或分组方案不一致")
    bench = table("bench.csv", read("bench.csv"), "bench_sha256")
    inputs = table("inputs.csv", read("inputs.csv"), "record_id")
    if set(inputs) != {r["record_id"] for r in manifest} or set(bench) != {
        r["bench_sha256"] for r in manifest
    }:
        raise ValueError("登记表与预测输入或台架清单不匹配")
    for r in manifest:
        key = r["bench_sha256"]
        if bench[key]["lot_id"] != r["lot_id"]:
            raise ValueError("台架和登记表批次不一致")
        row = inputs[r["record_id"]]
        for k in (key, row["project_sha256"], row["wind_sha256"]):
            attachment(k)
    info = dict(protocol=sha(PROTOCOL.read_bytes()), files=files)
    if predictions:
        factors = series("factors.json", "calibration")
        if not all(0.05 <= v <= 5 for v in factors.values()):
            raise ValueError("训练倍率超出草案界限")
        info["drag_scale"] = median(factors.values())
        series("predicted.json", "validation")
        series("unscaled.json", "validation")
    return info


def verify(folder, stage, receipt):
    if stage not in ("inputs", "predictions"):
        raise ValueError("Unknown stage")
    raw = (folder / (stage + ".lock.json")).read_bytes()
    if not re.fullmatch("[0-9a-f]{64}", receipt) or sha(raw) != receipt:
        raise ValueError("封存单与独立保存的指纹不符")
    doc = json.loads(raw, object_pairs_hook=unique)
    if doc["stage"] != stage or doc["record"] != reported(
        folder, stage == "predictions"
    ):
        raise ValueError("封存内容已改变")
    if stage == "predictions":
        verify(folder, "inputs", doc["inputs_receipt"])
    return doc


def seal(folder, stage, receipt=None):
    if stage not in ("inputs", "predictions"):
        raise ValueError("Unknown stage")
    if stage == "predictions":
        verify(folder, "inputs", receipt or "")
    record = reported(folder, stage == "predictions")
    if stage == "predictions":
        locked = verify(folder, "inputs", receipt)["record"]
        if any(record["files"][k] != v for k, v in locked["files"].items()):
            raise ValueError("封存期间输入发生变化")
    commit = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
    ).strip()
    changed = subprocess.check_output(
        [
            "git",
            "status",
            "--porcelain",
            "--",
            "rocket",
            "tools",
            "docs/FLIGHT_PREREGISTRATION.md",
        ],
        cwd=ROOT,
    )
    doc = dict(
        stage=stage,
        record=record,
        created_utc=datetime.now(timezone.utc).isoformat(),
        protocol_status="draft",
        commit=commit,
        source_modified=bool(changed),
        version=__version__,
        python=platform.python_version(),
        numpy=numpy.__version__,
        scipy=scipy.__version__,
    )
    if stage == "predictions":
        doc["inputs_receipt"] = receipt
    data = (json.dumps(doc, indent=2, allow_nan=False, sort_keys=True) + "\n").encode()
    with (folder / (stage + ".lock.json")).open("xb") as out:
        out.write(data)
    return sha(data)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "action",
        choices=("inputs", "predictions", "verify-inputs", "verify-predictions"),
    )
    cli.add_argument("folder", type=Path)
    cli.add_argument("--receipt", help="单独保管的封存单 SHA-256")
    a = cli.parse_args()
    try:
        if a.action.startswith("verify-"):
            verify(a.folder, a.action.removeprefix("verify-"), a.receipt or "")
            print("文件与封存单一致。盲法和测量质量仍需独立核验。")
        else:
            print(seal(a.folder, a.action, a.receipt))
    except (OSError, ValueError, csv.Error) as error:
        cli.error(str(error))
