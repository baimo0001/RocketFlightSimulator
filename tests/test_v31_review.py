"""Crossing ambiguities, independent preset comparisons and archived replay."""

import json
import os
from pathlib import Path

import numpy as np
import pytest

from rocket.accelerator import Point
from tools.research.descent31 import crossings, durations, run
from tools.research.fast_trace import compare

ARCHIVE = Path("validation/development/v31")


def test_preserve_repeated_crossings_and_eliminate_clock_offset():
    heights = [0, 500, 400, 200, 80, 150, 50, 20]
    t = np.arange(len(heights))
    a = crossings(t, heights)
    assert a[100] == pytest.approx([3 + 100 / 120, 5.5])
    assert durations(a)["400-50"] == [4.0]
    for k, values in durations(crossings(t + 42, heights)).items():
        assert values == pytest.approx(durations(a)[k])
    for invalid in [t * 0, t[:-1], np.full(len(t), float("inf"))]:
        with pytest.raises(ValueError):
            crossings(invalid, heights)
    with pytest.raises(ValueError, match="Missing"):
        crossings(t[:-2], heights[:-2])


@pytest.mark.skipif(
    Point is None or os.getenv("NEBULA_PURE_PYTHON") == "1",
    reason="Requires the native grid",
)
def test_pinned_public_descent():
    archive = json.loads((ARCHIVE / "descent.json").read_bytes())
    cases = run()["cases"]
    for name, row in cases.items():
        saved = archive["cases"][name]
        for h, times in row["observed_crossings_s"].items():
            assert times == pytest.approx(
                saved["observed_crossings_s"][str(h)], abs=1e-10
            )
        assert len(row["observed_crossings_s"][100]) == (2 if name == "ndrt" else 1)
        for profile, values in row["profiles"].items():
            assert values["durations_s"] == pytest.approx(
                saved["profiles"][profile]["durations_s"], abs=0.001
            )
        assert row["profiles"]["builtin_fixed"]["durations_s"] == pytest.approx(
            row["profiles"]["builtin_tight"]["durations_s"], abs=0.0001
        )


def test_trace_distinguishes_state_from_accepted_step():
    base = dict(
        input_hash="a",
        project_hash="b",
        events=["burnout"],
        wind="power",
        xy=[1.0, 0.0],
        archive_mm=[0.0, 0.0],
    )
    a = dict(base, steps=[[0, "boost", 1.0, 1.0, [0.0]], [0, "boost", 2.0, 1.0, [1.0]]])
    b = dict(
        base, steps=[[0, "boost", 1.0, 1.0, [1e-16]], [0, "boost", 2.1, 1.1, [2.0]]]
    )
    assert compare(a, a)["first"] == {}
    delta = compare(a, b)["first"]
    assert delta["state"]["index"] == 1
    assert delta["step"]["index"] == delta["step_1ns"]["index"] == 2
    with pytest.raises(ValueError):
        compare(a, dict(b, input_hash="wrong"))


def test_six_reconstructed_endpoint_pairs_match_both_archives():
    replay = json.loads((ARCHIVE / "fast_divergence.json").read_bytes())
    archive = json.loads((ARCHIVE / "fast_cases.json").read_bytes())
    assert len(replay["cases"]) == len(archive["cases"]) == 6
    for original in archive["cases"]:
        row = replay["cases"][f"{original['suite']}-{original['index']}"]
        mm = original["delta_mm"]
        assert row["delta_mm"] == mm
        assert row["archive_mm"] == [[0, mm], [mm, 0]]
        step = row["first"]["step"]
        assert step["a"][1] == step["b"][1] == "boost"
        assert step["a"][3] != step["b"][3]
        assert row["first"]["state"]["index"] <= step["index"]


def test_benchmarks_have_paired_rows_and_complete_audits():
    from tools.research.batch31 import summarize

    baseline = json.loads((ARCHIVE / "recovery-m2.json").read_bytes())["batches"]
    for name in ("ndrt", "bella"):
        (row,) = baseline[name]["runs"]
        assert row["dual"] == (name == "ndrt")
        assert row["paths"] == {"fixed-DOP853": 1000}
        assert row["checks"]["grid_check"]["compared"] == 10
        assert row["checks"]["reference_check"]["compared"] == 2
    for name in ("m2", "windows-2025", "macos-15-intel"):
        data = json.loads((ARCHIVE / f"batch-{name}.json").read_bytes())
        assert set(data["batches"]) == {"ndrt", "bella", "gust"}
        for case, group in data["batches"].items():
            if case in baseline:
                assert group["project_sha256"] == baseline[case]["project_sha256"]
            rows = group["runs"]
            assert summarize(rows) == group["comparison"]
            for row in rows:
                assert row["trials"] == 500 and row["workers"] == 4
                if row["preset"] == "fixed":
                    assert row["paths"] == {"fixed-DOP853": 500}
                    assert row["checks"]["grid_check"]["compared"] == 5
                    assert row["checks"]["reference_check"]["compared"] == 1
                    assert all(v["status"] == "ok" for v in row["checks"].values())
