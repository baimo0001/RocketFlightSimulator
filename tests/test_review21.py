"""Offline integrity checks on the 2.1 follow-up, including negative results."""

from copy import deepcopy

import pytest

from tools.research import descent_scale, friction_review, gust_cpu, wind_ramp
from tools.research.review21 import DATA, read


def test_guard_and_native_replay():
    review = friction_review.analyze(read(DATA / "guard.json.gz"))
    assert review["total"] == 432 and not review["changed"]
    assert review["low_margin_nodes"][304007] == [2, 2, 2]
    assert friction_review.native() == 50604190785


def test_ramp_controls_and_tail():
    rows = read(DATA / "wind.json.gz")
    result = wind_ramp.summarize(rows)
    assert len(result["groups"]) == 8 and len(result["detail"]) == 9
    for group in result["groups"]:
        assert not group["failures"]
        assert group["power_count"] == group["count"] // 2
        assert group["changed"] == ([] if group["count"] == 120 else [303038, 303167])
    for group in result["rail"]:
        if group["guide"]:
            assert group["count"] == 192 and group["mm"][-1] < 20
        else:
            assert group["count"] == 18 and group["mm"][0] > 100
    with pytest.raises(ValueError):
        wind_ramp.summarize(rows[:-1])


def test_tolerance_and_liftoff_controls():
    plateau, case, control = read(DATA / "margin.json.gz")
    assert [r["index"] for r in (plateau, case, control)] == [304003, 304007, 304007]
    assert control["mode"] == "constant"
    for item in (case, control):
        assert [m["refine"] for m in item["mesh"]] == [1, 2, 4, 8]
        assert all(len(m["nodes"]) == 2 for m in item["mesh"])
    assert plateau["refs"][0]["errors_nm"][-1] > 60
    assert plateau["refs"][1]["errors_nm"][-1] < 1
    assert case["refs"][1]["errors_nm"][0] > 900
    cells = read(DATA / "liftoff.json.gz")
    assert len(cells) == 10 and all(r["friction_nodes"] == 2 for r in cells)
    assert cells[-3]["cells"] == ["before"] and cells[-3]["peak_nm"] < 50
    assert cells[-2]["cells"] == ["after"] and cells[-2]["peak_nm"] > 900


def test_scale_is_explanatory_only():
    values = read(DATA / "descent.json.gz")
    report = descent_scale.analyze(values)
    assert report["failed"] and report["count"] == 120
    assert report["ratio"] == pytest.approx(0.95885635)
    assert report["matched_ratio"] == pytest.approx(1.03159437)
    assert report["improved_time_local"] == 112
    assert report["new_closer"] == 113
    changed = deepcopy(values)
    changed[0]["new"] += 0.1
    with pytest.raises(ValueError):
        descent_scale.analyze(changed)


def test_block_interval():
    assert gust_cpu.interval([2.0] * 9) == {"median": 2.0, "ci95": [2.0, 2.0]}
    assert gust_cpu.interval(range(1, 10))["median"] == 5
    with pytest.raises(ValueError):
        gust_cpu.interval([1, float("nan")])


def test_interpreter_remains_nonrepeatable():
    from tools.research.or_interpreter import analyze

    rows = read(DATA / "xint.json.gz")
    report = analyze(rows)
    assert report["cases"] == 120 and report["changed_xy"] == 55
    assert report["above_mm"] == 25
    assert report["changed_state"] == report["changed_log_sha256"] == 103
    assert report["RECOVERY_DEVICE_DEPLOYMENT"] == 0
    assert report["GROUND_HIT"] == 102 and report["changed_xy_same_state"] == 0
    assert report["max_m"] == pytest.approx(0.78838587)
    rows["repeat_2"]["runtime"]["jdk"] = "mixed mode"
    with pytest.raises(ValueError):
        analyze(rows)


def test_worker_accounting_and_paired_bootstrap():
    import json
    from tools.ci.fixed_gust import ROOT

    rows = read(DATA / "cpu.json.gz")
    old = json.loads((ROOT / "gust_pair_1000.json").read_bytes())["rows"][0]
    assert all(rows[0][k] == old[k] for k in ("input_sha256", "physical_sha256"))
    result = gust_cpu.analyze(rows)
    assert result["high_start"] == []
    assert result["high_any"] == [5, 12, 14, 31, 32]
    assert result["cpu_s"]["median"] == pytest.approx(7.49304448)
    assert result["cpu_s"]["ci95"] == pytest.approx([7.16635611, 8.00012275])
    assert result[gust_cpu.WALL]["median"] == pytest.approx(6.75963990)
    assert result["lsoda"]["discarded_fraction"] == pytest.approx(0.079857098)
    assert result["lsoda"]["nfev"]["discarded_boost"] == 1811507
    assert result["fixed"]["nfev"]["discarded"] == 0
    with pytest.raises(ValueError):
        gust_cpu.analyze(rows[:-1])
    changed = deepcopy(rows)
    changed[0]["cpu_s"] += 1
    with pytest.raises(ValueError):
        gust_cpu.analyze(changed)
    rows[2]["nfev"]["discarded_boost"] += 1
    with pytest.raises(ValueError):
        gust_cpu.analyze(rows)
