"""Audit Kechuang observations offline. HTML and log attachments stay outside the repo."""

import argparse
import csv
from collections import Counter
from datetime import date, datetime
from decimal import Decimal
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import unicodedata

ROOT = Path(__file__).resolve().parent
SITE = "https://www.kechuang.org"
MULTIPLE = {
    "90052": 2,
    "88515": 2,
    "89035": 2,
    "12067": 2,
    "62553": 3,
    "22989": 2,
    "88133": 2,
    "83928": 2,
}
SHARED_PASSAGES = {"88515", "89035", "12067", "83928"}
MEASURED = {"机载高度计", "气压计", "地面丈量", "气压高度拟合", "机载记录分析", "GPS"}
METRICS = {
    "m": {
        "峰高",
        "水平距离",
        "横向跨度",
        "飞行距离待核",
        "故障发生高度",
        "故障发生距离",
        "高度待核",
        "途中高度",
        "斜飞可见段",
        "落点距离待核",
    },
    "km": {"峰高", "降速趋稳高度", "分离部件找回距离"},
    "s": {
        "下降时间",
        "故障发生时间",
        "点火至落地时间",
        "留空时间",
        "级间延时",
        "落地计时",
        "遥测失联时间",
    },
    "°": {"离架偏斜角"},
    "m/s": {"降速", "空速", "最大速度"},
}
QUALIFIERS = {
    "约",
    "近",
    "报告值",
    "区间",
    "略高于",
    "大于",
    "小于",
    "读数",
    "测距值",
    "拟合值",
    "不高于",
}
RF_SHA = "674ab074819ed3269d4545152256402585e1e786401bc4166eebf77571ecc0a6"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read_table(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream, strict=True))
    for i, row in enumerate(rows, 2):
        require(
            None not in row and all(v or k == "区间上端" for k, v in row.items()),
            f"{path.name} 行 {i} 有缺项或多余列",
        )
        require(
            all(not v.lstrip().startswith(("=", "+", "-", "@")) for v in row.values()),
            f"{path.name} 行 {i} 有公式前缀",
        )
    return rows


def check_row(row, index):
    key = row["飞次编号"]
    tid = row["主题编号"]
    require(key == f"KC{index:03d}" and tid.isdigit(), f"{key} 编号错误")
    require(
        date.fromisoformat(row["主题首发日"]) <= date(2026, 12, 29), f"{key} 日期错误"
    )
    require(
        row["证据级别"] == ("1" if row["记录依据"] in MEASURED else "2"),
        f"{key} 证据级别与记录依据不符",
    )
    require(row["指标"] in METRICS.get(row["单位"], set()), f"{key} 单位错误")
    require(row["限定词"] in QUALIFIERS, f"{key} 限定词未知")
    value = Decimal(row["数值"])
    endpoint = row["区间上端"]
    require(value.is_finite() and value > 0, f"{key} 数值错误")
    require(bool(endpoint) == (row["限定词"] == "区间"), f"{key} 区间缺项")
    if endpoint:
        require(
            Decimal(endpoint).is_finite() and Decimal(endpoint) > value,
            f"{key} 区间错误",
        )
    if row["来源位置"] == "主帖":
        require(row["证据链接"] == f"{SITE}/t/{tid}", f"{key} 主帖链接错误")
    else:
        require(
            re.fullmatch(r"\d+楼", row["来源位置"])
            and re.fullmatch(re.escape(SITE) + r"/p/\d+", row["证据链接"]),
            f"{key} 回复链接错误",
        )
    require(
        int(row["段序"]) >= 1 and re.fullmatch(r"[0-9a-f]{64}", row["证据段SHA256"]),
        f"{key} 证据定位错误",
    )


@lru_cache(maxsize=4)
def sections(path):
    # Optional dependencies are needed only to check an existing private archive.
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(path.read_bytes(), "lxml", from_encoding="utf-8")
    result = {}
    for node in soup.select("[data-type=nkc-render-content]"):
        container = node.find_parent(class_="single-post-container")
        if container:
            link = container.select_one(
                'a[href="/p/' + container.get("data-pid", "") + '"]'
            )
            if not link:
                continue
            url, floor = SITE + link["href"], link.get_text(strip=True)
        else:
            url, floor = f"{SITE}/t/{path.stem}", "主帖"
        for tag in node.select("blockquote,span.quote,pre,code,.quote,script,style"):
            tag.decompose()
        for tr in node.select("tr"):
            tr.replace_with(
                " | ".join(x.get_text(strip=True) for x in tr.select("th,td")) + "\n"
            )
        for tag in node.select("p,br,li,div,h1,h2,h3,h4,h5,hr"):
            tag.insert_after("\n")
        lines = [
            " ".join(s.split()) for s in node.get_text("").splitlines() if s.strip()
        ]
        result[(url, floor)] = lines
    return result


def check_evidence(row, pages):
    key = row["飞次编号"]
    content = sections(pages / (row["主题编号"] + ".html"))
    lines = content[(row["证据链接"], row["来源位置"])]
    line = lines[int(row["段序"]) - 1]
    require(
        hashlib.sha256(line.encode()).hexdigest() == row["证据段SHA256"],
        f"{key} 证据段变动",
    )
    text = unicodedata.normalize("NFKC", line)
    # Only the forms actually seen in these posts. These are not measurement conversions.
    for old, new in (
        ("5,60m", "50,60m"),
        ("二三十米", "20,30米"),
        ("两百", "200"),
        ("一百", "100"),
        ("半米", "0.5米"),
        ("十秒", "10秒"),
        ("十多米", "10多米"),
        ("三米", "3米"),
        ("两米", "2米"),
        ("一秒", "1秒"),
    ):
        text = text.replace(old, new)
    for field in ("数值", "区间上端"):
        require(row[field] in text, f"{key} 数值未在证据段中找到")


def audit(rows, exclusions, supplement, pages=None):
    blocked = set()
    for row in exclusions:
        tid = row["主题编号"]
        require(row["来源"] == f"{SITE}/t/{tid}", f"{tid} 排除项链接错误")
        if row["排除范围"] == "全帖":
            blocked.add(tid)
    topics = Counter(r["主题编号"] for r in rows)
    require(
        len(rows) >= 100 and len(set(r["飞行事件"] for r in rows)) == len(rows),
        "飞行事件重复或不足",
    )
    require(not (set(topics) & (blocked | {"91270", "77902", "92068"})), "混入排除项")
    require({k: n for k, n in topics.items() if n > 1} == MULTIPLE, "同帖多飞次未登记")
    passages = {}
    for index, row in enumerate(rows, 1):
        check_row(row, index)
        if pages is not None:
            check_evidence(row, pages)
        passages.setdefault(row["证据段SHA256"], []).append(row["主题编号"])
    require(
        sorted(tids for tids in passages.values() if len(tids) > 1)
        == sorted([k, k] for k in SHARED_PASSAGES),
        "出现未登记的重复证据段",
    )
    by_id = {r["飞次编号"]: r for r in rows}
    observed = {(r["飞次编号"], r["指标"]) for r in rows}
    for extra in supplement:
        key = extra["飞次编号"]
        main = by_id[key]
        check_row(extra, int(key[2:]))
        require(
            all(
                main[f] == extra[f]
                for f in ("飞行事件", "模型分组", "主题首发日", "主题编号")
            ),
            f"{key} 附加观测关联错误",
        )
        pair = key, extra["指标"]
        require(pair not in observed, f"{key} 同一指标重复")
        observed.add(pair)
        if pages is not None:
            check_evidence(extra, pages)
    return {
        "flights": len(rows),
        "supplementary_values": len(supplement),
        "flights_with_extras": len({r["飞次编号"] for r in supplement}),
        "observations": len(observed),
        "events_reporting_peak": sum(metric == "峰高" for _, metric in observed),
        "topics": len(topics),
        "distinct_passages": len(passages),
        "documented_exclusions": len(exclusions),
        "by_grade": Counter(r["证据级别"] for r in rows),
        "by_group": Counter(r["模型分组"] for r in rows),
        "by_primary_metric": Counter(r["指标"] for r in rows),
        "pages_checked": pages is not None,
    }


def rf_summary(path):
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == RF_SHA, "RF19 附件与原始记录不符")
    timestamps = []
    for line in raw.decode("ascii").splitlines():
        fields, _, stamp = line.partition("---")
        values = [int(v) for v in fields.split(",")]
        require(len(values) == 4, "RF19 数据列数错误")
        timestamps.append(datetime.strptime(stamp, "%Y/%m/%d %H:%M:%S %z"))
    require(timestamps == sorted(timestamps), "RF19 时间戳回退")
    return {
        "source": f"{SITE}/p/191176",
        "sha256": RF_SHA,
        "samples": len(timestamps),
        "unique_whole_second_timestamps": len(set(timestamps)),
        "samples_in_each_second": list(Counter(timestamps).values()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--pages", type=Path, help="已保存的科创主题页，文件名为主题编号.html"
    )
    parser.add_argument("--pressure-log", type=Path, help="53915 第18楼 LOG.txt")
    parser.add_argument("--rf-log", type=Path, help="23095 第19楼 data.txt")
    args = parser.parse_args()
    result = audit(
        read_table(ROOT / "flights.csv"),
        read_table(ROOT / "exclusions.csv"),
        read_table(ROOT / "supplement.csv"),
        args.pages,
    )
    if args.pressure_log:
        from review_pressure import review

        result["pressure"] = review(args.pressure_log)
        require(
            result["pressure"]
            == json.loads((ROOT / "pressure_53915.json").read_text(encoding="utf-8")),
            "气压复核与存档不一致",
        )
    if args.rf_log:
        result["rf"] = rf_summary(args.rf_log)
    result["tables_sha256_lf"] = {
        name: hashlib.sha256(
            (ROOT / name).read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        for name in ("flights.csv", "exclusions.csv", "supplement.csv")
    }
    reference = ROOT / "audit_record.json"
    if reference.is_file():
        reference_data = json.loads(reference.read_text(encoding="utf-8"))
        for key, value in result.items():
            if key != "pages_checked":
                require(reference_data.get(key) == value, f"{key} 与归档复核结果不符")
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
