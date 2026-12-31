"""Fixed, interleaved H5 trials. Validate all six raw series before applying limits."""

import hashlib
import json
import os
from pathlib import Path
import platform
from statistics import median
import subprocess
import sys
import tempfile
import zipfile

from tools.ci.chart_gate import FIXTURE, TARGETS, check_measurement

GATES = Path(__file__).resolve().parents[2] / "validation/release/v42/gates.json"
RULES = json.loads(GATES.read_bytes())["H5"]


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def native():
    machine = platform.system(), platform.machine().lower()
    return next(key for key, value in TARGETS.items() if value == machine)


def evaluate(data, *, packaged, target, candidate):
    runs = data["series"]
    if os.environ.get("GITHUB_ACTIONS") == "true":
        expected = os.environ.get("VERIFIED_RUN") or os.environ["GITHUB_RUN_ID"]
        if (
            data.get("run") != expected
            or data.get("attempt") != 1
            or data.get("commit") != os.environ["GITHUB_SHA"]
        ):
            raise ValueError("H5 record from another run or revision")
    if len(
        {
            hashlib.sha256(json.dumps(r["raw"], sort_keys=True).encode()).digest()
            for r in runs
        }
    ) != len(runs):
        raise ValueError("Repeated raw data in H5 timing series")
    if (
        [r["role"] for r in runs] != RULES["order"]
        or [r["ordinal"] for r in runs] != list(range(1, 7))
        or data["platform"] != target
        or data["candidate"] != candidate
        or data["gates_sha256"] != digest(GATES)
        or data["baseline"]
        != (
            RULES["base_sha256"][target]
            if packaged
            else json.loads(GATES.read_bytes())["baseline"]
        )
        or len({r["raw"]["logical_cpus"] for r in runs}) != 1
    ):
        raise ValueError("Wrong H5 round, order, runner or artifact")
    samples = {"base": [], "candidate": []}
    for row in runs:
        v = check_measurement(
            row["raw"], packaged=packaged, target=target, enforce=False
        )
        if len(row["raw"]["warm"]) != RULES["warm"]:
            raise ValueError("Wrong warm sample count")
        samples[row["role"]].append(v * 1000)
    if any(len(v) != RULES["rounds"] for v in samples.values()):
        raise ValueError("H5 requires exactly three pairs")
    base, actual = map(median, (samples["base"], samples["candidate"]))
    result = dict(
        p95_ms=samples, base_ms=base, candidate_ms=actual, ratio=actual / base
    )
    print(result, flush=True)
    if actual > RULES["p95_ms"][target] or actual > base * RULES["max_ratio"]:
        raise ValueError("H5 median exceeds absolute or relative limit")
    return result


def measure(out, base, candidate, commands, packaged):
    if os.environ.get("GITHUB_RUN_ATTEMPT", "1") != "1":
        raise ValueError("No repeated timing attempts")
    out = out.resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        raise FileExistsError(out)
    rawdir = out.with_suffix(".rounds")
    rawdir.mkdir()
    data = dict(
        platform=native(),
        baseline=base,
        candidate=candidate,
        gates_sha256=digest(GATES),
        run=os.getenv("GITHUB_RUN_ID"),
        attempt=int(os.getenv("GITHUB_RUN_ATTEMPT", "1")),
        commit=os.getenv("GITHUB_SHA")
        or subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        series=[],
    )
    for i, role in enumerate(RULES["order"], 1):
        path = rawdir / f"{i}-{role}.json"
        cwd, cmd = commands[role]
        subprocess.run(
            [*cmd, str(path), "--project", str(FIXTURE)],
            cwd=cwd,
            check=True,
            timeout=540,
        )
        data["series"].append(
            dict(ordinal=i, role=role, raw=json.loads(path.read_bytes()))
        )
    with out.open("x", encoding="utf8") as stream:
        json.dump(data, stream, indent=2, allow_nan=False)
    return data


def paired_packages(binary, archive, baseline, out):
    tag = native()
    if digest(baseline) != RULES["base_sha256"][tag]:
        raise ValueError("Wrong v4.1.0 baseline package")
    with tempfile.TemporaryDirectory(prefix="rfs-410-") as tmp:
        root = Path(tmp)
        if sys.platform == "darwin":
            subprocess.run(["ditto", "-x", "-k", baseline, root], check=True)
            old = (
                root / "RocketFlightSimulator.app/Contents/MacOS/RocketFlightSimulator"
            )
        else:
            with zipfile.ZipFile(baseline) as z:
                z.extractall(root)
            old = root / "RocketFlightSimulator/RocketFlightSimulator.exe"
        commands = {
            k: (None, [str(exe), "--chart-check"])
            for k, exe in [("base", old), ("candidate", binary)]
        }
        return measure(out, digest(baseline), digest(archive), commands, True)


def source(base, out):
    folders = {"base": Path(base), "candidate": Path.cwd()}
    commits = {
        k: subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=p, text=True
        ).strip()
        for k, p in folders.items()
    }
    if commits["base"] != json.loads(GATES.read_bytes())["baseline"]:
        raise ValueError("Expected v4.1.0 source")
    commands = {
        k: (p, [sys.executable, "-m", "tools.v2_load_timing"])
        for k, p in folders.items()
    }
    data = measure(out, commits["base"], commits["candidate"], commands, False)
    evaluate(data, packaged=False, target=native(), candidate=commits["candidate"])


if __name__ == "__main__":
    source(Path(sys.argv[1]), Path(sys.argv[2]))
