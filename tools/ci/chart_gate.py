"""Apply the same chart latency gate to source and frozen applications, without NumPy."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import platform

FIXTURE = Path(__file__).resolve().parents[2] / "tests/fixtures/v16/project.json"
# Route M6. Use the rounded v4.0 measurements as the ceilings outside Intel macOS.
LIMIT_S = {
    ("Darwin", "x86_64"): 1.0,
    ("Darwin", "arm64"): 0.735,
    ("Windows", "amd64"): 0.502,
}


TARGETS = {
    "macOS-x86_64": ("Darwin", "x86_64"),
    "macOS-arm64": ("Darwin", "arm64"),
    "Windows-x64": ("Windows", "amd64"),
}


def _fixture_hashes(target):
    data = FIXTURE.read_bytes()
    if target is None:
        return {hashlib.sha256(data).hexdigest()}
    # A downstream Linux job can recheck the raw Windows checkout, including
    # the LF -> CRLF conversion made by Git on some Windows runners.
    lf = data.replace(b"\r\n", b"\n")
    choices = (lf, lf.replace(b"\n", b"\r\n")) if target == "Windows-x64" else (lf,)
    return {hashlib.sha256(content).hexdigest() for content in choices}


def check_measurement(report, *, packaged, target=None, enforce=True):
    machine = TARGETS[target] if target is not None else (platform.system(), platform.machine().lower())
    limit = LIMIT_S[machine]
    cpus = report["logical_cpus"]
    workers = report["background"]
    if (
        (report["system"], report["architecture"].lower()) != machine
        or report["packaged"] is not packaged
        or report.get("translated") is not False
        or report["input_sha256"] not in _fixture_hashes(target)
        or report["unit"] != "seconds"
        or report["trigger"] != "edit and immediately run"
        or report["first_trigger_ms"] != 500
        or report["warmup"] != "after map"
        or report["below_normal"] is not False
        or type(cpus) is not int or cpus <= 0
        or len(workers) != max(1, min(6, round(0.625 * cpus)))
        or any(
            r["flights"] <= 0 or not 0 < r["cpu_s"] < math.inf or not 0 < r["wall_s"] < math.inf
            for r in workers
        )
        or len(report["warm"]) != 20
    ):
        raise ValueError("Unexpected chart benchmark configuration")
    for row in [report["cold"], *report["warm"]]:
        if (
            not 0 < row["primary"] <= row["chart"] < math.inf
            or not 0 < row["comparison"] < math.inf
            or row["including_comparison"] != max(row["comparison"], row["chart"])
        ):
            raise ValueError("Incomplete chart or model comparison")
    # NumPy's linear percentile of exactly 20 warm samples, zero-based rank 18.05.
    values = sorted(r["chart"] for r in report["warm"])
    p95 = values[18] + 0.05 * (values[19] - values[18])
    if not math.isclose(report["p95"]["chart"], p95, rel_tol=1e-12):
        raise ValueError("Chart P95 differs from the raw measurements")
    print(f"{machine} full chart P95 {p95:.6f} s, limit {limit:.3f} s", flush=True)
    if enforce and p95 > limit:
        raise ValueError("Full chart latency exceeds the platform limit")
    return p95


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--packaged", action="store_true")
    args = parser.parse_args()
    check_measurement(json.loads(args.report.read_bytes()), packaged=args.packaged)
