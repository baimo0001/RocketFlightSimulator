"""Recompute the sensitivity summaries with no numerical or GUI dependencies."""

import json
from pathlib import Path
from statistics import median
from hashlib import sha256

HERE = Path(__file__).resolve().parent


def error(rows, prediction, measurement="observed_m"):
    values = [
        100 * (row[prediction] - row[measurement]) / row[measurement] for row in rows
    ]
    absolute = list(map(abs, values))
    return dict(
        n=len(rows),
        median_abs_pct=median(absolute),
        max_abs_pct=max(absolute),
        within_10_pct=sum(1 for v in absolute if v <= 10),
        overestimated=sum(1 for v in values if v > 0),
    )


def summarise(rows):
    base = {}
    for family in ("Emerald", "TopShot", "G69", "all"):
        sel = [r for r in rows if r["airframe"] == family or family == "all"]
        base[family] = {
            "primary": error(sel, "primary_m"),
            "default_plume": error(sel, "default_plume_m"),
            "median_change_m": median(
                r["default_plume_m"] - r["primary_m"] for r in sel
            ),
        }
    pairs = [r for r in rows if "slcf_peak_m" in r]
    diffs = [abs(r["raven_minus_slcf_m"]) for r in pairs]
    pct = [r["sensor_abs_pct_of_raven"] for r in pairs]
    paired = {
        "n": len(pairs),
        "median_abs_diff_m": median(diffs),
        "max_abs_diff_m": max(diffs),
        "median_abs_pct_vs_raven": median(pct),
        "max_abs_pct_vs_raven": max(pct),
        "primary_to_slcf": error(pairs, "primary_m", "slcf_peak_m"),
        "primary_to_openrocket": error(pairs, "primary_m", "openrocket_m"),
        "openrocket_to_raven": error(pairs, "openrocket_m"),
    }
    weather = {}
    for batch in ("2017-06-30", "2017-12-14"):
        group = [row for row in rows if row.get("weather_date") == batch]
        weather[batch] = {
            k: error(group, k)
            for k in (
                "primary_m",
                "temperature_only_m",
                "weather_mph_m",
                "weather_ms_m",
                "weather_and_logged_pressure_m",
            )
        }
    return dict(plume=base, g69_pairing=paired, weather=weather)


def verify(review_file, parent_dir):
    sources = json.loads((HERE / "sources.json").read_bytes())
    report = json.loads(review_file.read_bytes())
    source = (parent_dir / "results.json").read_bytes().replace(b"\r\n", b"\n")
    if sha256(source).hexdigest() != sources["primary_results_sha256"]:
        raise ValueError("Unexpected primary archive")
    ref = {
        r["file"]: r
        for r in json.loads(source)["records"]
        if r.get("sensor") == "Raven" and "excluded" not in r
    }
    rows = report["records"]
    if (
        len(rows) != len(ref)
        or len(rows) != 27
        or {r["file"] for r in rows} != ref.keys()
    ):
        raise ValueError("Expected each of the original 27 Raven flights exactly once")
    for row in rows:
        old = ref[row["file"]]
        if (row["observed_m"], row["primary_m"], row["airframe"]) != (
            old["observed_m"],
            old["predicted_m"],
            old["airframe"],
        ):
            raise ValueError("Changed primary result")
        if row["airframe"] == "G69":
            if (
                row["raven_peak_m"] != row["observed_m"]
                or row["raven_minus_slcf_m"] != row["observed_m"] - row["slcf_peak_m"]
            ):
                raise ValueError("Inconsistent altimeter pairing")
            if row["slcf_file"] != row["file"].split("_FIP")[0] + ".pf2":
                raise ValueError("Mismatched flight identifier")
    if report["summary"] != summarise(rows):
        raise ValueError("Review summary does not match the per-flight records")
    if (
        len({r.get("slcf_file") for r in rows if "slcf_file" in r}) != 11
        or len(report["gnss"]) != 4
    ):
        raise ValueError("Incomplete secondary measurements")
    print(
        "Confirmed 27 primary flights, 11 secondary SLCF traces and 4 GNSS diagnostics."
    )


if __name__ == "__main__":
    verify(HERE / "results.json", HERE.parent)
