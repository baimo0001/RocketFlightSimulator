"""Validate release text and the exact ZIPs tested on separate native runners."""

import argparse
import hashlib
import json
from pathlib import Path
import zipfile

from rocket import __version__
from tools.ci.bundle_docs import MANUALS, ROOT
from tools.ci.chart_gate import TARGETS
from tools.ci.v42_timing import evaluate
from tools.ci.v42_policy import claims, gates


def check_manuals(root=ROOT):
    notes = f"docs/releases/v{__version__}.md"
    required = {"README.md", "CHANGELOG.md", notes}
    if not required <= MANUALS:
        raise ValueError("Current release notes missing from offline manuals")
    if root == ROOT:
        claims((root / notes).read_text(encoding="utf8"), json.loads((root / "validation/development/v42/cross.json").read_bytes()))
    for name in sorted(MANUALS):
        body = (root / name).read_text(encoding="utf-8-sig")
        if "尚未发布" in body or (name in required and __version__ not in body):
            raise ValueError(f"Draft or stale release material: {name}")


def check_executable(archive, name, launch, fingerprint):
    expected = TARGETS[name]
    if (
        (launch["os"], launch["arch"].lower()) != expected
        or (fingerprint["system"], fingerprint["architecture"].lower()) != expected
        or fingerprint["extension"] is not True
    ):
        raise ValueError(f"Wrong native platform or missing accelerator: {name}")
    member = (
        "RocketFlightSimulator/RocketFlightSimulator.exe"
        if name == "Windows-x64"
        else "RocketFlightSimulator.app/Contents/MacOS/RocketFlightSimulator"
    )
    with zipfile.ZipFile(archive) as bundle:
        if bundle.namelist().count(member) != 1:
            raise ValueError(f"Missing or duplicate executable: {name}")
        with bundle.open(member) as handle:
            if hashlib.file_digest(handle, "sha256").hexdigest() != fingerprint["executable_sha256"]:
                raise ValueError(f"Tested executable differs from the ZIP: {name}")


def check_archives(archives, checks):
    for name in ("Windows-x64", "macOS-arm64", "macOS-x86_64"):
        label = "Windows" if name == "Windows-x64" else name
        archive = archives / f"RocketFlightSimulator-{label}-v{__version__}.zip"
        folder = checks / ("platform-" + name)
        launch = json.loads((folder / "launch.json").read_bytes())
        first = (folder / "check-1.json").read_bytes()
        report = json.loads(first)
        if (
            hashlib.sha256(archive.read_bytes()).hexdigest() != launch["zip_sha256"]
            or first != (folder / "check-2.json").read_bytes()
            or report["platform"]["version"] != __version__
            or not report["platform"]["packaged"]
            or report["count"] != gates()["H2"]["package_cases"]
            or not report["passed"]
            or report["failures"]
        ):
            raise ValueError(f"Unverified release package: {name}")
        check_executable(archive, name, launch, report["platform"])
        chart = (folder / "chart.json").read_bytes()
        if hashlib.sha256(chart).hexdigest() != launch.get("chart_sha256"):
            raise ValueError(f"Chart report differs from the packaged measurement: {name}")
        evaluate(json.loads(chart), packaged=True, target=name, candidate=launch["zip_sha256"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archives", type=Path)
    parser.add_argument("--checks", type=Path)
    args = parser.parse_args()
    check_manuals()
    if args.archives or args.checks:
        if not (args.archives and args.checks):
            parser.error("Both directories required")
        check_archives(args.archives, args.checks)
    print("Release material checks passed", __version__)
