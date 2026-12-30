"""Check the archived one-flight arithmetic offline, without telemetry or third-party software."""

from hashlib import sha256
import json
from math import isclose
from pathlib import Path


HERE = Path(__file__).resolve().parent


def review(record):
    for line in (HERE / "frozen.sha256").read_text().splitlines():
        expected, name = line.split()
        if (
            sha256((HERE / name).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            != expected
        ):
            raise ValueError("Changed study inputs")
    if (
        record["source_commit"]
        != json.loads((HERE / "sources.json").read_bytes())["commit"]
        or record["independent_flights"] != 1
        or record["retrospective"] is not True
    ):
        raise ValueError("Unexpected flight or revision")
    data = record["observed"]
    measured = data["primary"]["peak_m"]
    if (
        data["original_count"] - data["adjacent_duplicates"] != data["retained_count"]
        or data["retained_count"] != 939
        or data["correction_counts"] != {"recorded": 841, "synthetic": 69}
        or not 0 < measured <= data["raw_maximum_m"]
        or data["raw_first_height_m"] <= 0
    ):
        raise ValueError("Inconsistent recording")
    runs = record["runs"]
    if (
        set(runs) != {"primary", "literal_fin", "ork_elevation"}
        or record["mapping"]["native_import"]
    ):
        raise ValueError("Unexpected projection or missing sensitivity run")
    for key, run in runs.items():
        expected = run["peak_m"] - measured
        percentage = 100 * abs(expected) / measured
        if (
            run["status"] != "landed"
            or run["solver"] != "LSODA"
            or not isclose(run["difference_m"], expected, abs_tol=1e-10)
            or not isclose(run["absolute_pct"], percentage, abs_tol=1e-10)
            or run["within_10_pct"] is not (percentage <= 10)
        ):
            raise ValueError(f"Invalid comparison: {key}")
    return measured, runs["primary"]["peak_m"], runs["primary"]["absolute_pct"]


if __name__ == "__main__":
    values = review(json.loads((HERE / "results.json").read_bytes()))
    print(
        "One retrospective flight. Measured %.2f m, predicted %.3f m, absolute error %.2f%%."
        % values
    )
