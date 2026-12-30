"""Offline replay of the original 4.0.0 desktop artifacts. Never contacts GitHub."""

import argparse
import filecmp
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from tools.ci.promotion import stage
from tools.ci.release_materials import check_executable

COMMIT = "d3ebb44b4adc91dd682defc6c6226b2828dd8bc7"
RUN = 52227077960


def review(snapshot, official, work):
    metadata = json.loads((snapshot / "snapshot.json").read_bytes())
    run, = [r for r in metadata["runs"] if r["id"] == RUN]
    if metadata["commit"] != COMMIT or metadata["desktop"] != RUN or run["conclusion"] != "success":
        raise ValueError("Expected the archived desktop run 56")
    artifacts = snapshot / "artifacts"
    packages = {}
    for name in ("Windows-x64", "macOS-arm64", "macOS-x86_64"):
        label = "Windows" if name == "Windows-x64" else name
        package = work / f"RocketFlightSimulator-{label}-v4.0.0.zip"
        with ZipFile(artifacts / f"desktop-{name}.zip") as bundle:
            package.write_bytes(bundle.read(package.name))
        with ZipFile(artifacts / f"platform-{name}.zip") as checks:
            launch = json.loads(checks.read("launch.json"))
            first = checks.read("check-1.json")
            second = checks.read("check-2.json")
        report = json.loads(first)
        platform = report["platform"]
        if (first != second or report["count"] != 100 or report["failures"] or not report["passed"]
                or platform["version"] != "4.0.0" or not platform["packaged"]
                or hashlib.sha256(package.read_bytes()).hexdigest() != launch["zip_sha256"]):
            raise ValueError(f"Original package failed verification: {name}")
        check_executable(package, name, launch, platform)
        packages[name] = dict(zip_sha256=launch["zip_sha256"], self_checks=[100, 100],
                              matching_checks_sha256=hashlib.sha256(first).hexdigest(),
                              executable_sha256=platform["executable_sha256"])
    files = stage(work, "v4.0.0", COMMIT)
    expected = {Path(name).name: sha for sha, name in (
        line.split() for line in (official / "SHA256SUMS.txt").read_text().splitlines()
    )}
    if {p.name for p in files[:-1]} != set(expected):
        raise ValueError("Unexpected official manifest")
    for path in files[:-1]:
        if (not filecmp.cmp(path, official / path.name, shallow=False)
                or hashlib.sha256(path.read_bytes()).hexdigest() != expected[path.name]):
            raise ValueError(f"Mismatch against published attachment: {path.name}")
    return dict(commit=COMMIT, run=RUN, offline=True, published=False, draft_created=False,
                chart_check_available_in_v400=False, packages=packages,
                source_sha256=expected[files[-2].name], byte_equal=[p.name for p in files[:-1]])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("official", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as temporary:
        print(json.dumps(review(args.snapshot, args.official, Path(temporary)), indent=2))
