"""One fixed, date-independent 14,000-case comparison for the 3.1.0 release."""

import argparse
import hashlib
from itertools import combinations
import json
import os
from pathlib import Path
import subprocess

from tools.ci import fixed_gust as fg
from tools.rules_dataset import digest

# Keep exactly the preselected matrix inputs. No day or run ID enters the seed.
CASES = range(1_003_000, 1_017_000)
REF = {f"reference-{i + 1}": CASES[i * 3500 : (i + 1) * 3500] for i in range(4)}
PARTS = {**REF, **{k: CASES for k in fg.PLATFORMS}}


def fingerprint():
    """Identify the release inputs, including nested sources and versioned assets."""
    tracked = subprocess.check_output(["git", "ls-files", "-z", "--", "rocket"])
    names = tracked.decode("utf-8").split("\0")[:-1]
    if "rocket/kernel.py" not in names:
        raise ValueError("Run in the Git working tree at the repository root")
    hashes = {}
    for name in [
        *names,
        "requirements.txt",
        "docs/V3_PROTOCOL.md",
        "tools/build_native.py",
        "tools/v2_invariants.py",
        "tools/verify_diagnostics.py",
        "tools/ci/fixed_gust.py",
        "tools/ci/continuous_grid.py",
    ]:
        data = Path(name).read_bytes()
        if b"\0" not in data:
            data = data.replace(b"\r\n", b"\n")
        hashes[name] = hashlib.sha256(data).hexdigest()
    return digest(hashes)


def capture(path, part, workers):
    data = fg.generate(path, workers, part in REF, indices=PARTS[part])
    data.update(source=fingerprint(), attempt=int(os.getenv("GITHUB_RUN_ATTEMPT", "1")))
    fg.write(path, data)


def compare(parts, source, commit, run, attempt):
    if set(parts) != set(PARTS) or not commit or not run:
        raise ValueError("Missing reference or native run")
    versions = {(p["numpy"], p["scipy"]) for p in parts.values()}
    if len(versions) != 1:
        raise ValueError("Mixed dependencies")
    rows = {}
    for key, data in parts.items():
        if (data["source"], data["commit"], data["run"], data["attempt"]) != (
            source,
            commit,
            str(run),
            attempt,
        ):
            raise ValueError("Mixed sources, commits or runs")
        platform = "macOS-arm64" if key in REF else key
        rows[key] = fg.validate(data, platform, key in REF, indices=PARTS[key])
    reference = [r for key in REF for r in rows[key]]
    if [r["index"] for r in reference] != list(CASES) or len(
        {r["body_hash"] for r in reference}
    ) != len(CASES):
        raise ValueError("Incomplete reference or repeated geometry")
    pairs = {k: fg.compare(reference, rows[k], indices=CASES) for k in fg.PLATFORMS}
    for a, b in combinations(fg.PLATFORMS, 2):
        pairs[a + "/" + b] = fg.compare(rows[a], rows[b], indices=CASES)
    passed = len(pairs) == 6 and all(
        m["n"] == len(CASES) and not m["failures"] for m in pairs.values()
    )
    report = dict(
        source=source,
        commit=commit,
        run=str(run),
        attempt=attempt,
        first=CASES.start,
        last=CASES.stop - 1,
        unique_cases=len(CASES),
        parts={k: v["rows_sha256"] for k, v in parts.items()},
        comparisons=pairs,
        passed=passed,
    )
    return dict(report, sha256=digest(report))


def download(folder):
    api = "repos/{owner}/{repo}/actions/workflows/continuous-grid.yml/runs?branch=main&per_page=1"
    info = json.loads(subprocess.check_output(["gh", "api", api]))["workflow_runs"][0]
    if (
        info["head_branch"] != "main"
        or info["status"] != "completed"
        or info["conclusion"] != "success"
    ):
        raise ValueError("The latest main grid run has not passed")
    folder.mkdir(parents=True, exist_ok=False)
    subprocess.run(
        [
            "gh",
            "run",
            "download",
            str(info["id"]),
            "--pattern",
            "grid31-*",
            "--dir",
            str(folder),
        ],
        check=True,
    )
    return info["head_sha"], str(info["id"]), info["run_attempt"]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=["capture", "compare", "review"])
    cli.add_argument("folder", type=Path)
    cli.add_argument("--part", choices=list(PARTS))
    cli.add_argument("--workers", type=int, default=3)
    args = cli.parse_args()
    folder = args.folder
    if args.action == "capture":
        if not args.part:
            cli.error("capture requires --part")
        capture(folder / (args.part + ".json"), args.part, args.workers)
        return
    review = args.action == "review"
    if review:
        build = download(folder)
    else:
        build = (
            os.environ["GITHUB_SHA"],
            os.environ["GITHUB_RUN_ID"],
            int(os.environ["GITHUB_RUN_ATTEMPT"]),
        )

    def read(key):
        name = key + ".json"
        if review:
            # Each runner can deliver multiple parts. Require exactly one copy.
            (path,) = folder.glob("grid31-*/" + name)
        else:
            path = folder / name
        return json.loads(path.read_bytes())

    report = compare({k: read(k) for k in PARTS}, fingerprint(), *build)
    if review and report != read("report"):
        raise ValueError("Recomputed comparison does not match the published report")
    fg.write(folder / "report.json", report)
    print(json.dumps(report, indent=2))
    if not report["passed"]:
        raise SystemExit("Grid comparison failed")


if __name__ == "__main__":
    main()
