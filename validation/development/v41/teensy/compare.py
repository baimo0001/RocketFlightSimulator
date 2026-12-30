"""Replay the two preregistered flights without storing any source logs or navigation."""

import argparse
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from rocket.flight import simulate
from rocket.flight_log import compare_flight_log, read_flight_log
from rocket.motor import build_motor

from .channels import require, save_csv, select
from .independent import verify
from .inputs import inputs


def assumptions(p):
    yield "primary", p
    warm = deepcopy(p)
    warm["launch"]["temperature_k"] = (66 - 32) * 5 / 9 + 273.15
    warm["wind"]["speed_m_s"] = 0.0
    yield "alternative_weather", warm
    proxy = deepcopy(p)
    proxy["body"]["powered_base_diameter_m"] = 0.029
    yield "motor_diameter_proxy", proxy


def compare(source, project, directory):
    qc, tables = select(source)
    records = {}
    hashes = {}
    for name, matrix in tables.items():
        path = directory / f"{source.stem}-{name}.csv"
        hashes[name] = save_csv(path, matrix)
        records[name] = read_flight_log(path)
        require(
            records[name]["source_sha256"] == hashes[name], "Import digest mismatch"
        )
    result = dict(file=source.name, quality=qc, normalized_sha256=hashes, scenarios={})
    for label, p in assumptions(project):
        flight = simulate(p, build_motor(p))
        require(flight["status"] == "landed", "Incomplete full flight")
        scenario = {
            "temperature_k": p["launch"]["temperature_k"],
            "wind_m_s": p["wind"]["speed_m_s"],
            "powered_base_diameter_m": p["body"]["powered_base_diameter_m"],
            "status": flight["status"],
            "warnings": flight["warnings"],
            "sensors": {},
        }
        for name, record in records.items():
            check = compare_flight_log(flight, record)
            verified = verify(tables[name], flight, check)
            # No absolute or relative coordinates. Only a missing landing error is retained.
            summary = {
                k: v
                for k, v in check["summary"].items()
                if "east" not in k and "north" not in k
            }
            scenario["sensors"][name] = {
                "summary": summary,
                "warnings": check["warnings"],
                "independent": verified,
            }
            print(
                source.name,
                label,
                name,
                summary["samples"],
                summary["apogee_absolute_pct"],
                flush=True,
            )
        result["scenarios"][label] = scenario
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("cache", "jar", "out"):
        parser.add_argument(arg, type=Path)
    parser.add_argument(
        "--fetch", action="store_true", help="Download only missing verified files"
    )
    args = parser.parse_args()
    if args.out.exists():
        parser.error("Choose a new output file")
    args.cache.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory() as temp:
        rows = [
            compare(fn, p, Path(temp))
            for fn, p in inputs(args.cache, args.jar, args.fetch)
        ]
    with args.out.open("x", encoding="utf-8") as out:
        json.dump({"records": rows}, out, ensure_ascii=False, allow_nan=False, indent=2)
        out.write("\n")


if __name__ == "__main__":
    main()
