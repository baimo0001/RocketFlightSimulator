"""Regression checks for the two Raven time bases and the NDRT field diagnosis."""

import json
from pathlib import Path

import numpy as np
import pytest

from tools.research.ndrt_recovery import (
    broken_line,
    duration,
    equivalent_area,
    run,
    sustained,
)

ARCHIVE = Path("validation/development/v31")


@pytest.fixture(scope="module")
def report():
    return run()


def test_independent_clocks_no_descent_accelerometer(report):
    axes = report["channels"]
    a, h = axes["axial_g"], axes["agl_m"]
    assert a["samples"] == h["samples"] == 1819
    assert (a["median_dt_s"], h["median_dt_s"]) == pytest.approx((0.0025, 0.05))
    assert a["last_s"] == 4.54625 < report["peak_first_s"] < h["last_s"] == 90.945
    assert axes["axial_samples_after_peak"] == 0
    assert h["bILBA"][-1] == [17.545, "b1111"]
    assert report["actual_ejection_s"] is report["actual_full_open_s"] is None


def test_spike_visible_but_not_timed_as_a_crossing(report):
    spike = report["pulse"]
    assert spike["first_after"][0] == 65.445
    assert spike["rebound"][0] == 66.145
    assert spike["apparent_vertical_m_s"] < -1200
    points = report["observed_crossings_s"]
    assert points[100] == pytest.approx([65.443, 67.819], abs=0.001)
    with pytest.raises(ValueError):
        duration(points, 100, 50)
    for fit in report["transition_fits"]:
        a, b = fit["excluded_after_through_s"]
        assert a == 65.395 and b >= 66.145


def test_bends_from_synthetic_heights_with_a_masked_disturbance():
    t = np.arange(0, 15, 0.05)
    z = 200 - 18 * t + 9 * np.maximum(t - 6, 0) + 5 * np.maximum(t - 10, 0)
    z[(t > 4) & (t <= 5)] -= 99
    fit = broken_line(t, z, 0, 14, (4, 5), (7, 11))
    assert fit["knot_s"] == pytest.approx([6, 10], abs=1e-5)
    assert fit["down_m_s"] == pytest.approx([18, 9, 4], abs=1e-5)
    assert sustained(np.arange(5), np.array([11, 7, 12, 9, 8]), 10) == 3


def test_system_area_scaling_and_air_speed():
    assert equivalent_area(10, 1.25, 10, 4) == pytest.approx(10)
    assert equivalent_area(20, 1.25, 10, 8) == pytest.approx(5)
    for v in [0, -1, np.inf, np.nan]:
        with pytest.raises(ValueError):
            equivalent_area(10, 1.25, 10, v)


def test_ndrt_replay_and_fit_against_archives(report):
    base = json.loads((ARCHIVE / "descent.json").read_bytes())["cases"]["ndrt"]
    saved = json.loads((ARCHIVE / "ndrt_recovery.json").read_bytes())
    assert saved["sources"] == report["sources"]
    split = ("400-200", "200-167.64", "167.64-80", "80-50")
    for column in ("observed_s", "predicted_s", "residual_s"):
        assert sum(report["intervals"][key][column] for key in split) == pytest.approx(
            report["intervals"]["400-50"][column]
        )
    for span in ("400-200", "200-50", "400-50"):
        interval = report["intervals"][span]
        assert interval["observed_s"] == pytest.approx(
            base["observed_durations_s"][span][0]
        )
        assert interval["predicted_s"] == pytest.approx(
            base["profiles"]["builtin_fixed"]["durations_s"][span], abs=0.001
        )
    for fit in report["transition_fits"][:-1]:
        assert 68 < fit["knot_s"][0] < 68.3
        assert 69.4 < fit["knot_s"][1] < 69.7
    assert report["dual_system_m2"] == pytest.approx(16.50453, abs=0.00001)
    for key, row in report["windows"].items():
        assert row["cda_m2"] == pytest.approx(saved["windows"][key]["cda_m2"])
    assert report["windows"]["40-25"]["cda_m2"] == pytest.approx(17.42, abs=0.01)
    assert report["windows"]["25-5"]["cda_m2"] > 30
    cases = report["alternatives"]
    assert (
        cases["area_from_40_25"]["residual_400_50_s"]
        > report["intervals"]["400-50"]["residual_s"]
    )
    assert cases["first_bend"]["residual_400_50_s"] == pytest.approx(1.42, abs=0.15)
    assert cases["merged_bend"]["residual_400_50_s"] < 0
