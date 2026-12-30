"""Offline consistency checks for the released summaries. No raw data required."""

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
        "Verified two flights, twelve comparisons and seven separate legacy screening records."
    )


if __name__ == "__main__":
    main()
