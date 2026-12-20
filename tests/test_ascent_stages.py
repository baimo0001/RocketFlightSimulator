"""Offline checks of the originally selected ascent cohort and replay."""

import json
import numpy as np
import pytest

from tools.research.ascent_stages import ROOT, analyze, sample, ex


def test_observers_align_boundaries():
    rows, summary = analyze()
    assert ex.matches(json.loads((ROOT / "summary.json").read_text()), summary)
    assert [g["count"] for g in summary.values()] == [31, 30, 1]
    for row in rows:
        assert abs(row["rail_dz_m"]) < 1e-9
        assert row["burn_dt_ms"] == 0
        assert abs(row["apex_dvz_m_s"]) < 1e-8
        assert 40 < row["apex_event_lag_ms"] < 51
        assert abs(row["peak_sampling_m"]) < 5e-6
        assert row["apex_dz_m"] == pytest.approx(
            row["guide_m"] + row["powered_m"] + row["coast_m"]
        )
        assert row["apex_dz_m"] == pytest.approx(
            row["inherited_m"] + row["remaining_m"]
        )
    assert summary["all"]["inherited_m"]["fraction"] == pytest.approx(
        0.3173715, abs=1e-6
    )
    assert summary["matched"]["remaining_m"]["abs_max"] < 0.008


def test_bracket_does_not_snap_to_the_next_sample():
    a = np.zeros(13)
    a[6] = 10.0
    b = a.copy()
    b[0] = 0.001
    b[3] = 0.009995
    b[6] = 9.99
    y = sample(a, b, 0.00035)
    assert y[3] == pytest.approx(0.0035 - 5 * 0.00035**2, abs=1e-14)
    assert y[6] == pytest.approx(9.9965)
    with pytest.raises(ValueError):
        sample(a, b, 0.002)


def test_geometry_controls_and_compiled_candidate():
    from tools.research.ascent_drag import summary

    data = json.loads((ROOT / "drag.json").read_text())
    scores = summary(data["records"])
    assert ex.matches(scores, data["scores"])
    for name, expected in (("frozen", (54, 26)), ("landing_001", (36, 10))):
        assert (
            tuple(
                len(scores[name][variant]["all120"]["outside"])
                for variant in ("archived", "paired")
            )
            == expected
        )
    compiled = json.loads((ROOT / "compiled.json").read_text())
    for (key, z, duration, e, n, mode), r in zip(
        compiled, data["records"], strict=True
    ):
        assert key == r["id"] and mode == "compiled"
        errors = (
            z - r["apogee_m"],
            duration - (r["t_land"] - r["t_dep"]),
            e - r["east_m"],
            n - r["north_m"],
        )
        assert max(map(abs, errors)) <= (0.0 if key.endswith("_matched") else 5e-6)
