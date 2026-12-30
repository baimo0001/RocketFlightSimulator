"""Offline consistency checks for the released summaries. No raw data required."""

import hashlib
import json
from math import isclose, isfinite
from pathlib import Path

HERE = Path(__file__).resolve().parent


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def verify(row):
    qc = row["quality"]
    scenarios = row["scenarios"]
    require(
        set(scenarios) == {"primary", "alternative_weather", "motor_diameter_proxy"},
        "Missing sensitivity scenario",
    )
    require(
        qc["selected"] == "ICM" and qc["lis_trigger_delta_s"] < 0 and qc["lis_issue"],
        "Inconsistent trigger decision",
    )
    require(
        qc["screens"]["icm_g"]["y"]["threshold_count"] > 0, "Missing saturation flag"
    )
    require(all(x["window_gaps"] == 0 for x in qc["clock"].values()), "Clock gap")
    for label, case in scenarios.items():
        diameter = 0.029 if label == "motor_diameter_proxy" else 0.0
        require(
            case["powered_base_diameter_m"] == diameter and case["status"] == "landed",
            "Unexpected assumptions or incomplete flight",
        )
        require(
            set(case["sensors"]) == set(row["normalized_sha256"]) == {"ICM", "LIS"},
            "Missing sensor comparison",
        )
        for name, result in case["sensors"].items():
            s = result["summary"]
            ref = result["independent"]
            trigger = qc["icm_trigger_s"] + (
                qc["lis_trigger_delta_s"] if name == "LIS" else 0
            )
            require(abs(s["log_trigger_s"] - trigger) <= 1e-9, "Wrong log clock")
            require(
                s["log_samples"] == qc["clock"]["ICM"]["selected"]
                and ref["pre_nominal_deployment_only"]["samples"]
                + ref["samples_at_or_after_nominal_deployment"]
                == s["samples"],
                "Window count mismatch",
            )
            for key in ("apogee_m", "apogee_time_s"):
                delta = s["simulated_" + key] - s["measured_" + key]
                require(
                    isclose(s["difference_" + key], delta, rel_tol=0, abs_tol=1e-9),
                    "Wrong peak delta",
                )
            error = 100 * abs(s["difference_apogee_m"]) / s["measured_apogee_m"]
            require(
                isclose(s["apogee_absolute_pct"], error, rel_tol=0, abs_tol=1e-8),
                "Wrong peak error",
            )
            require(
                s["measured_rail_exit_speed_m_s"] is None
                and s["landing_error_m"] is None,
                "Missing measurement was filled",
            )
            diff = ref["max_absolute_discrepancy"]
            require(
                0 <= diff["clock_s"] <= 1e-9 and 0 <= diff["value"] <= 1e-8,
                "Independent check failed",
            )
            for key in ("roll_rad_s", "angular_speed_rad_s", "axial_m_s2"):
                value = s["rmse_" + key]
                require(isfinite(value) and value >= 0, "Invalid RMSE")
    return scenarios["primary"]["sensors"][qc["selected"]]["summary"]


def verify_packages(rows, saved):
    def digest(name):
        return hashlib.sha256((HERE / name).read_bytes()).hexdigest()

    expected = {
        (r["file"], sensor): (
            sha,
            r["scenarios"]["primary"]["sensors"][sensor]["summary"],
        )
        for r in rows
        for sensor, sha in r["normalized_sha256"].items()
    }
    apps = saved["applications"]
    require(
        saved["flight_count"] == len(rows)
        and set(apps) == {"arm64", "x86_64"}
        and saved["source_sha256"] == digest("packaged.py")
        and saved["frozen_sha256"] == digest("results.json"),
        "Changed packaged audit sources, applications or flights",
    )
    for arch, app in apps.items():
        records = app["records"]
        require(
            app["architecture"] == arch
            and app["translated"] is (arch == "x86_64")
            and len(records) == len(expected)
            and {(r["file"], r["sensor"]) for r in records} == set(expected)
            and app["total_frames"] == sum(r["frames"] for r in records),
            "Wrong platform, inputs or frame count",
        )
        maxima = {}
        for row in records:
            key = (row["file"], row["sensor"])
            sha, source = expected[key]
            independent = row["independent_max_error"]
            delta = row["delta_from_frozen_summary"]
            require(
                row["normalized_sha256"] == sha
                and row["frames"] == source["samples"]
                and row["log_samples"] == source["log_samples"]
                and row["calc_path"] == "compiled"
                and row["aligned_csv_matches_json"]
                and row["warnings_equal"]
                and 0 <= independent["clock_s"] <= 1e-9
                and 0 <= independent["value"] <= 1e-8
                and row["apogee_absolute_pct"] - source["apogee_absolute_pct"]
                == delta.get("apogee_absolute_pct", 0),
                f"{arch} packaged result mismatch for {key}",
            )
            for field, diff in delta.items():
                require(
                    source.get(field) is not None and 0 < abs(diff) <= 1e-8,
                    f"Unexpected packaged metric change for {field}",
                )
                maxima[field] = max(maxima.get(field, 0), abs(diff))
        require(
            app["max_abs_delta_by_quantity"] == maxima
            and (arch != "arm64" or not maxima),
            f"Wrong {arch} difference summary",
        )


def main():
    rows = json.loads((HERE / "results.json").read_bytes())["records"]
    files = json.loads((HERE / "sources.json").read_bytes())["files"]
    require(
        len(rows) == 2
        and [row["file"] for row in rows] == [r["file"] for r in files[:2]],
        "Unexpected primary flight list",
    )
    for row in rows:
        s = verify(row)
        print(row["file"], s["samples"], f"{s['apogee_absolute_pct']:.2f}%")
    verify_packages(rows, json.loads((HERE / "packaged.json").read_bytes()))
    old = json.loads((HERE / "screen2019.json").read_bytes())["records"]
    sources = json.loads((HERE / "sources2019.json").read_bytes())
    expected = {
        x["url"].rsplit("/", 1)[1] for x in sources if x["url"].endswith(".TXT")
    }
    require(
        len(old) == len(expected) == 7
        and {r["file"] for r in old} == expected
        and not any(r["body_axes_confirmed"] for r in old),
        "Old logs should be screening only",
    )
    print(
        "Verified two flights, twelve comparisons, both desktop summaries "
        "and seven separate legacy screening records."
    )


if __name__ == "__main__":
    main()
