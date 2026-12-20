"""Prepare a blinded roster from input identifiers only. Never read flight outcomes."""

import argparse
from collections import Counter
import csv
import hashlib
import io
import json
from pathlib import Path
import re

from tools.research.flight_score import roles


FIELDS = ("record_id", "configuration_id", "airframe_id", "lot_id", "bench_sha256")


def inspect_roster(raw):
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""))
    if reader.fieldnames != list(FIELDS):
        raise ValueError("只接收输入登记表的五列，禁止混入观测值或预先分配角色")
    records, counts, seen = [], Counter(), set()
    owners = {}
    for row in reader:
        if None in row or not all(v and v == v.strip() for v in row.values()):
            raise ValueError(f"登记表第 {reader.line_num} 行有缺项、多余列或首尾空白")
        group = row["configuration_id"]
        if row["record_id"] in seen:
            raise ValueError("重复飞行编号")
        seen.add(row["record_id"])
        counts[group] += 1
        if not re.fullmatch("[a-fA-F0-9]{64}", row["bench_sha256"]):
            raise ValueError("台架原始文件须填写完整 SHA-256")
        row["bench_sha256"] = row["bench_sha256"].lower()
        for field in ("airframe_id", "lot_id", "bench_sha256"):
            if owners.setdefault((field, row[field]), group) != group:
                raise ValueError(f"{field} 跨构型组重复，需复核分组")
        records.append(row)
    if len(counts) > 15 or any(n > 4 for n in counts.values()):
        raise ValueError("构型或组内数量超过当前方案，不自动删行")
    complete = len(counts) == 15 and set(counts.values()) == {4}
    report = dict(
        records=len(records),
        groups=len(counts),
        by_group=dict(counts),
        missing=60 - len(records),
        complete=complete,
        roster_sha256=hashlib.sha256(raw).hexdigest(),
    )
    if not complete:
        return report, None
    allocation = roles(counts)
    manifest = [dict(r, role=allocation[r["configuration_id"]]) for r in records]
    return report, manifest


def write_manifest(path, rows):
    if rows is None:
        raise ValueError("登记未满 15 组，每组 4 次，尚不能生成角色清单")
    payload = (json.dumps(rows, indent=2, ensure_ascii=False) + "\n").encode()
    with path.open("xb") as stream:
        stream.write(payload)
    return hashlib.sha256(payload).hexdigest()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("roster", type=Path)
    cli.add_argument("--manifest", type=Path, help="仅在完整登记后写入新的计分清单")
    args = cli.parse_args()
    try:
        summary, rows = inspect_roster(args.roster.read_bytes())
        if args.manifest:
            summary["manifest_sha256"] = write_manifest(args.manifest, rows)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    except (OSError, ValueError, csv.Error) as error:
        cli.error(str(error))
