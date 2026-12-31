"""Deterministic standalone tutorial and offline HTML manual, built from tracked files."""

import base64
import json
from html import escape
from pathlib import Path
import posixpath
import re
import subprocess
import unicodedata
from urllib.parse import quote, unquote, urlsplit
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

from tools.ci.bundle_docs import ROOT, MANUALS

LESSONS = ["docs/USAGE.md", "docs/FLIGHT_LOG.md", "docs/THRUST_BATCH.md"]
CSS = """body{font:17px/1.75 system-ui,sans-serif;margin:auto;max-width:960px;padding:1.25em;color:#162329}a{color:#00635e}nav{border-bottom:2px solid #00635e;padding:1em 0}nav a{display:inline-block;margin-right:1.4em}h1,h2,h3{line-height:1.3;margin-top:1.75em}h2{border-top:1px solid #ccc;padding-top:1em}img{max-width:100%;height:auto}pre,.table{overflow:auto}pre{background:#f1f5f6;padding:1em}code,a{overflow-wrap:anywhere}table{border-collapse:collapse;font-size:.94em}th,td{padding:.55em;border:1px solid #ccd6d8;vertical-align:top}th{background:#edf5f3}summary{cursor:pointer}article{margin-bottom:3em}@media print{nav{display:none}article{break-before:page}}"""


def slug(label):
    return "".join(
        c
        for c in label.strip().lower()
        if c in "-_ "
        or unicodedata.category(c)[0] in "LN"
        or unicodedata.category(c) == "Mn"
    ).replace(" ", "-")


def html_name(f):
    return "开始阅读.html" if f == "docs/README.md" else f[:-3] + ".html"


def inline(path, mime):
    return (
        "data:"
        + mime
        + ";base64,"
        + base64.b64encode((ROOT / path).read_bytes()).decode()
    )


def render(f, files, tag, tutorial=False):
    from markdown_it import MarkdownIt
    from bs4 import BeautifulSoup

    md = (
        MarkdownIt("commonmark", {"html": True}).enable("table").enable("strikethrough")
    )
    doc = BeautifulSoup(
        md.render((ROOT / f).read_text(encoding="utf-8-sig")), "html.parser"
    )
    seen = set()
    for h in doc.find_all(re.compile("^h[1-6]$")):
        key = slug(h.get_text())
        name = key
        n = 0
        while name in seen:
            n += 1
            name = f"{key}-{n}"
        seen.add(name)
        h["id"] = (f"s{LESSONS.index(f)}-" if tutorial else "") + name
    for table in doc.find_all("table"):
        table.wrap(doc.new_tag("div", attrs={"class": "table"}))
    for el in doc.find_all(["a", "img"]):
        attr = "href" if el.name == "a" else "src"
        href = el.get(attr, "")
        u = urlsplit(href)
        if u.scheme or u.netloc:
            if href.startswith(
                "https://raw.githubusercontent.com/baimo0001/RocketFlightSimulator/main/examples/"
            ):
                target = "examples/坡地.csv"
            else:
                continue
        else:
            target = (
                posixpath.normpath(
                    posixpath.join(posixpath.dirname(f), unquote(u.path))
                )
                if u.path
                else f
            )
        fragment = unquote(u.fragment)
        tail = "#" + fragment if fragment else ""
        if tutorial and target in LESSONS:
            link = (
                "#s" + str(LESSONS.index(target)) + ("-" + fragment if fragment else "")
            )
        elif (
            tutorial and target in files and target.endswith((".png", ".csv", ".json"))
        ):
            mime = {
                ".png": "image/png",
                ".csv": "text/csv",
                ".json": "application/json",
            }[Path(target).suffix]
            link = inline(target, mime)
            if attr == "href":
                el["download"] = Path(target).name
        elif not tutorial and target in files:
            name = html_name(target) if target.endswith(".md") else target
            link = (
                posixpath.relpath(name, posixpath.dirname(html_name(f)) or ".") + tail
            )
        else:
            mode = "tree" if (ROOT / target).is_dir() else "blob"
            link = (
                f"https://github.com/baimo0001/RocketFlightSimulator/{mode}/{tag}/"
                + quote(target)
                + tail
            )
        el[attr] = link
    return str(doc)


def page(tag, menu, body):
    return (
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>RocketFlightSimulator {escape(tag)}</title><style>{CSS}</style><body><nav><b>RocketFlightSimulator {escape(tag)}</b><br>{menu}</nav>"
        + body
        + "</body></html>"
    ).encode()


def write(z, name, raw):
    entry = ZipInfo(name, date_time=(2026, 12, 31, 0, 0, 0))
    entry.external_attr = 0o100644 << 16
    z.writestr(entry, raw, compress_type=ZIP_DEFLATED)


def study():
    """Only derived values are embedded; the historical log files stay private."""
    records = json.loads((ROOT / "validation/development/v42/g69.json").read_bytes())[
        "records"
    ]
    entries = []
    for row in records:
        date, _, number = row["file"].split("_")[1:4]
        entries.append(
            [
                date + " · " + number,
                row["peak_m"],
                row["nominal"]["peak_m"],
                row["integral"]["peak_m"],
                row["gap_pct"],
                row["lateral_g"],
            ]
        )
    return """<section id="case"><h2>动手核对一条 G69 记录</h2>
<p>选一次历史飞行，查看默认模型的峰高，以及只匹配前 2 秒轴向比力积分后的峰高。横向扰动较大时，动力段匹配后仍可能有很大误差。</p>
<label>飞次 <select id="flight"></select></label>
<figure id="bars" style="margin:1em 0"></figure><p id="finding" aria-live="polite"></p>
<p>这是事后诊断。峰高没用于匹配，但同批记录已用于发现问题。不能把残差直接归于阻力，也不能据此判定实物推力。</p>
<script>
const examples=RECORDS, selector=document.getElementById('flight');
examples.forEach((r,i)=>selector.add(new Option(r[0],i)));
function showCase(){
 const [label,measured,nominal,fit,gap,lateral]=examples[selector.selectedIndex];
 const chart=document.getElementById('bars');chart.replaceChildren();
 [measured,nominal,fit].forEach((v,i)=>{
 const bar=document.createElement('div'), text=document.createElement('div');
 text.textContent=['实测','默认模型','积分匹配'][i]+'　'+v.toFixed(1)+' m'+(i?'　误差 '+(100*(v/measured-1)).toFixed(1)+'%':'');
 bar.style.cssText='height:14px;margin:4px 0 12px;width:'+v/13+'%;background:'+['#334960','#b25b30','#007c70'][i];
 chart.append(text,bar);
 });
 document.getElementById('finding').textContent='轴向积分缺口 '+gap.toFixed(1)+'%　横向 RMS '+lateral.toFixed(2)+' g';
}
selector.onchange=showCase;selector.selectedIndex=10;showCase();
</script></section>""".replace(
        "RECORDS", json.dumps(entries, allow_nan=False).replace("<", "\\u003c")
    )


def build(folder, tag):
    tracked = set(
        subprocess.check_output(
            ["git", "ls-files", "-z", "--", "examples", "docs/images", "docs/licenses"],
            cwd=ROOT,
        )
        .decode()
        .split("\0")
    ) - {""}
    files = (
        tracked
        | MANUALS
        | {"LICENSE", "THIRD_PARTY_NOTICES.md", "rocket/assets/flight-card.schema.json"}
    )
    manual = folder / f"RocketFlightSimulator-Manual-{tag}.zip"
    tutorial = folder / f"RocketFlightSimulator-Tutorial-{tag}.html"
    menu = "".join(
        f'<a href="#s{i}">{title}</a>'
        for i, title in enumerate(("入门练习", "飞控误差分解", "试车批次"))
    )
    content = "".join(
        f'<article id="s{i}">' + render(f, files, tag, True) + "</article>"
        for i, f in enumerate(LESSONS)
    )
    menu += '<a href="#case">G69 复核</a>'
    raw = page(tag, menu, content + study())
    if b'<img src="http' in raw or "上升段误差分解" not in raw.decode():
        raise ValueError("Incomplete offline tutorial")
    with tutorial.open("xb") as out:
        out.write(raw)
    with ZipFile(manual, "x") as z:
        write(z, "交互教程.html", raw)
        for f in sorted(files):
            if f.endswith(".md"):
                name = html_name(f)
                base = posixpath.dirname(name) or "."
                menu = "".join(
                    f'<a href="{posixpath.relpath(dest, base)}">{title}</a>'
                    for dest, title in [
                        ("开始阅读.html", "手册首页"),
                        ("交互教程.html", "交互教程"),
                        ("docs/FLIGHT_LOG.html", "飞控核对"),
                        ("docs/THRUST_BATCH.html", "试车批次"),
                    ]
                )
                write(z, name, page(tag, menu, render(f, files, tag)))
            else:
                write(z, f, (ROOT / f).read_bytes())
    return [manual, tutorial]
