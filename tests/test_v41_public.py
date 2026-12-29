"""Offline integrity and synthetic tests for the independent flight archive."""

import json
from statistics import median

import pytest

from validation.development.v41.public.compare import HERE, peak


def test_filter_middle_and_reject_unbracketed_or_unsorted_height():
    height, t, raw = peak(
        list(enumerate([0.0, 1.0, 3.0, 7.0, 900.0, 6.0, 5.0, 4.0, 1.0, 0.0]))
    )
    assert (height, t, raw) == (6.0, 3.0, 900.0)
    with pytest.raises(ValueError):
        peak(list(enumerate(range(10))))
    with pytest.raises(ValueError):
        peak([(0, 0), (1, 2), (1, 3), (3, 4), (4, 1)])


def test_manifest_census_includes_every_rejection_and_no_repeat():
    files = json.loads((HERE / "manifest.json").read_bytes())["files"]
    report = json.loads((HERE / "results.json").read_bytes())
    records = report["records"]
    assert len({i["sha256"] for i in files}) == len(files) == 40
    logs = {i["url"].split("/")[-1] for i in files if not i["url"].endswith(".ork")}
    assert len(logs) == len(records) == 36
    assert logs == {r["file"] for r in records}
    assert sum("excluded" in r for r in records) == 8
    assert (
        len(
            {
                (r["observed_m"], r["log_peak_s"])
                for r in records
                if r.get("sensor") == "Raven"
            }
        )
        == 27
    )
    for sensor, count in [("Raven", 27), ("GGA", 1)]:
        rows = [r for r in records if r.get("sensor") == sensor]
        s = report["summary"][sensor]
        errors = [abs(r["predicted_m"] / r["observed_m"] - 1) * 100 for r in rows]
        assert s["n"] == len(rows) == count
        assert median(errors) == pytest.approx(s["median_abs_pct"])
        assert max(errors) == pytest.approx(s["max_abs_pct"])
        assert sum(e <= 10 for e in errors) == s["within_10_pct"]
        if sensor == "Raven":
            assert all(r["axial_n"] > 0 for r in rows)
        else:
            assert abs(rows[0]["baseline_to_end_m"]) > 800.0
