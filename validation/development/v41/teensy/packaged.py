"""Export the frozen 2021 flights with a locally built macOS application.

The two sensor conversions are alternate measurements of each flight.
Do not retain the converted logs, coordinates or time series in the summary.
"""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from rocket import __version__
from rocket.project import save_project
from .channels import require, save_csv, select
from .independent import verify
from .inputs import inputs


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def check_csv(path, points):
    with path.open(newline="", encoding="utf-8-sig") as stream:
        rows = csv.DictReader(stream)
        require(rows.fieldnames == list(points[0]), "Changed CSV columns")
        for i, (row, point) in enumerate(zip(rows, points, strict=True)):
            if {k: float(v) for k, v in row.items()} != point:
                raise ValueError(f"Changed numeric output at frame {i}")


def check_record(binary, source, project, record, sensor, matrix):
    with TemporaryDirectory(prefix="rfs-log-") as folder:
        root = Path(folder)
        input_file = root / f"{source.stem}-{sensor}.csv"
        normalized = save_csv(input_file, matrix)
        require(
            record["normalized_sha256"][sensor] == normalized, "Changed sensor input"
        )
        project_file = root / "project.json"
        save_project(project, project_file)
        dest = root / "export"
        subprocess.run(
            [
                binary,
                "--project",
                project_file,
                "--run",
                "--flight-log",
                input_file,
                "--export",
                dest,
            ],
            check=True,
            timeout=300,
            stdout=subprocess.DEVNULL,
            cwd=root,
        )
        require(digest(input_file) == normalized, "Log modified")
        full = json.loads((dest / "result.json").read_bytes())
        require(full["version"] == __version__, "Wrong build")
        f, c = full["flight"], full["flight_log"]
        require(f["status"] == "landed", "Incomplete flight")
        require(c["source_sha256"] == normalized, "Different imported log")
        require(c["summary"]["samples"] == len(c["aligned"]) > 0, "Missing comparisons")
        check_csv(dest / "flight_log.csv", c["aligned"])
        for file in ("flight_log.png", "report.html", "replay.html"):
            require((dest / file).stat().st_size > 0, "Missing export")
        independent = verify(matrix, f, c)
        prior = record["scenarios"]["primary"]["sensors"][sensor]
        fields = prior["summary"]
        summary = {k: c["summary"][k] for k in fields}
        require(summary["samples"] == fields["samples"], "Changed comparison window")
        changes = {}
        for k, expected in fields.items():
            if expected is None:
                require(summary[k] is None, f"Unexpected value for {k}")
            elif summary[k] != expected:
                changes[k] = summary[k] - expected
        return dict(
            file=source.name,
            sensor=sensor,
            calc_path=f["calc_path"],
            normalized_sha256=normalized,
            csv_sha256=digest(dest / "flight_log.csv"),
            aligned_csv_matches_json=True,
            log_samples=summary["log_samples"],
            frames=summary["samples"],
            apogee_absolute_pct=summary["apogee_absolute_pct"],
            delta_from_frozen_summary=changes,
            warnings_equal=c["warnings"] == prior["warnings"],
            independent_max_error=independent["max_absolute_discrepancy"],
        )


def audit(cache, jar, archive, check):
    saved = json.loads(Path(__file__).with_name("results.json").read_bytes())["records"]
    expected = json.loads(check.read_bytes())["platform"]
    with TemporaryDirectory(prefix="rfs-app-") as target:
        subprocess.run(["ditto", "-x", "-k", archive.resolve(), target], check=True)
        app = Path(target) / "RocketFlightSimulator.app"
        subprocess.run(["codesign", "--verify", "--deep", "--strict", app], check=True)
        binary = app / "Contents/MacOS/RocketFlightSimulator"
        require(
            digest(binary) == expected["executable_sha256"], "Unverified executable"
        )
        result = dict(
            zip_sha256=digest(archive),
            executable_sha256=digest(binary),
            architecture=expected["architecture"],
            records=[],
        )
        for (source, project), row in zip(inputs(cache, jar), saved, strict=True):
            require(source.name == row["file"], "Unexpected input")
            _, tables = select(source)
            for sensor, matrix in tables.items():
                record = check_record(binary, source, project, row, sensor, matrix)
                result["records"].append(record)
                print(record["file"], sensor, record["frames"], flush=True)
        require(len(result["records"]) == 4, "Expected two sensors per flight")
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("cache", "jar", "archive", "check", "output"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new output file")
    results = audit(args.cache, args.jar, args.archive, args.check)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(results, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")
