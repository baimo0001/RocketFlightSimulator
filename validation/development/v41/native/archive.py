"""Compare local grid replays to the preserved 4.0.0 arm64 results of run 56."""

import argparse
import json
from pathlib import Path
from zipfile import ZipFile

from tools.ci import fixed_gust as fg
from tools.ci.continuous_grid import CASES, PARTS, REF
from .grid import INPUTS

REPORT = "fcf3d8bd7b970c8ebd110a19c007fbc755bd0c0268e4eb6f1e4e77eb58cc27b4"
ARM = "macOS-arm64"
KEYS = ("system", "arch", "python", "numpy", "scipy", "commit", "run")


def read_archive(folder):
    with ZipFile(folder / "grid31-report.zip") as archive:
        summary = json.loads(archive.read("report.json"))
    if (
        summary.pop("sha256") != REPORT
        or fg.digest(summary) != REPORT
        or not summary["passed"]
    ):
        raise ValueError("Expected the original successful 4.0.0 report")
    parts = {}
    for shard in range(2):
        with ZipFile(folder / f"grid31-{shard}.zip") as archive:
            for path in archive.namelist():
                name = Path(path).stem
                if name in parts or name not in {ARM, *REF}:
                    raise ValueError("Unexpected grid part")
                data = json.loads(archive.read(path))
                if any(
                    summary[key] != data[key]
                    for key in ("source", "commit", "run", "attempt")
                ):
                    raise ValueError("Mixed archived runs")
                if data["rows_sha256"] != summary["parts"][name]:
                    raise ValueError("Changed archived rows")
                parts[name] = fg.validate(data, ARM, name in REF, indices=PARTS[name])
    if set(parts) != {ARM, *REF}:
        raise ValueError("Incomplete archived grid")
    reference = [r for name in REF for r in parts[name]]
    if len({r["body_hash"] for r in reference}) != len(CASES):
        raise ValueError("Expected unique geometry")
    return dict(
        report_sha256=REPORT,
        commit=summary["commit"],
        run=summary["run"],
        arm64_fixed_sha256=fg.digest(parts[ARM]),
        arm64_reference_sha256=fg.digest(reference),
    ), {"fixed": parts[ARM], "adaptive": reference}


def compare(folder, archived, include_reference):
    rows = {}
    results = {}
    runtime = None
    for key, stem in (("fixed", "native"), ("adaptive", "reference")):
        if key == "adaptive" and not include_reference:
            break
        record = json.loads((folder / f"{stem}-14000.json").read_bytes())
        current = {k: record[k] for k in KEYS}
        if (
            current["run"]
            or record["inputs_sha256"] != INPUTS
            or (runtime and current != runtime)
        ):
            raise ValueError(
                "Expected local replays of the same inputs, runtime and version"
            )
        runtime = current
        rows[key] = fg.validate(record, ARM, key == "adaptive", indices=CASES)
        results[key] = dict(
            rows_sha256=record["rows_sha256"],
            equal_to_v400=sum(
                fg.digest(a) == fg.digest(b)
                for a, b in zip(archived[key], rows[key], strict=True)
            ),
            against_v400=fg.compare(archived[key], rows[key], indices=CASES),
        )
    results["fixed_vs_v400_reference"] = fg.compare(
        archived["adaptive"], rows["fixed"], indices=CASES
    )
    return dict(runtime=runtime, results=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifacts", type=Path)
    parser.add_argument("folder", type=Path, nargs="+")
    parser.add_argument("--with-reference", action="store_true")
    args = parser.parse_args()
    meta, archived = read_archive(args.artifacts)
    runs = [compare(folder, archived, args.with_reference) for folder in args.folder]
    print(
        json.dumps(
            dict(archive=meta, inputs_sha256=INPUTS, runs=runs),
            indent=2,
            allow_nan=False,
        )
    )
    for run in runs:
        for entry in run["results"].values():
            comparison = entry.get("against_v400", entry)
            if comparison["n"] != len(CASES) or comparison["failures"]:
                raise SystemExit(1)


if __name__ == "__main__":
    main()
