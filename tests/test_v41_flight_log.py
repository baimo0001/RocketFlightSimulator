"""Measured-clock alignment, incomplete records and independent CG specific-force checks."""

import csv
import json
import math
from pathlib import Path

import numpy as np
import pytest

from rocket.atmosphere import G0
from rocket.dynamics import FlightDynamics
from rocket.flight_log import (
    FORCES,
    REQUIRED,
    attach_log,
    compare_flight_log,
    read_flight_log,
    trigger_index,
)
from rocket.models import build_models
from rocket.motor import build_motor
from rocket.pipeline import run_project
from rocket.project import default_project, load_project, ProjectError

DEMO = Path(__file__).resolve().parents[1] / "examples/飞控核对"
CSV = DEMO / "合成飞控.csv"


@pytest.fixture(scope="module")
def result():
    return run_project(load_project(DEMO / "六自由度单级.json"), compare_models=False)


def test_projected_accelerometer_on_pad_and_in_free_fall():
    p = default_project()
    p["rigid_body"] = {}
    p["wind"].update(mode="constant", speed_m_s=0.0)
    p["launch"]["variable_gravity"] = False
    d = FlightDynamics(p, build_motor(p), {}, build_models(p), (0.0, 0.0, 1.0), {})
    y = (0.0,) * 6 + (math.cos(0.2), 0.0, math.sin(0.2), 0.0, 0.0, 0.0, 0.0)
    pad = d.evaluate(4.0, y, True, True)["rigid"]
    assert [pad[k] for k in FORCES] == pytest.approx(
        [-G0 * math.sin(0.4), 0.0, G0 * math.cos(0.4)]
    )
    falling = d.evaluate(4.0, y, False, True)["rigid"]
    assert all(abs(falling[k]) < 1e-12 for k in FORCES)


def test_offset_roundtrip_and_optional_values(result):
    a = attach_log(result, CSV)
    assert "flight_log" not in result
    log = a["flight_log"]
    s = log["summary"]
    assert s["log_trigger_s"] - s["simulation_trigger_s"] == pytest.approx(12.0)
    assert s["rmse_roll_rad_s"] == pytest.approx(0.02, abs=2.0e-7)
    assert s["rmse_angular_speed_rad_s"] > 0 and s["rmse_axial_m_s2"] < 1.0e-5
    assert s["samples"] == len(log["aligned"]) > 300
    assert abs(s["difference_apogee_m"]) < 0.01
    assert abs(s["difference_rail_exit_speed_m_s"]) < 0.001
    assert s["landing_error_m"] is None
    assert s["window_start_s"] <= log["aligned"][0]["time_s"]
    assert log["aligned"][-1]["time_s"] < s["window_stop_exclusive_s"]
    json.dumps(log, allow_nan=False)


def test_gps_is_optional_requires_a_real_landing_and_uses_two_coordinates(result):
    flight = result["flight"]
    record = read_flight_log(CSV)
    record["observed"] = dict(
        landing_east_m=flight["east_m"] - 3.0, landing_north_m=flight["north_m"] + 4.0
    )
    s = compare_flight_log(flight, record)["summary"]
    assert s["landing_error_m"] == pytest.approx(5.0)
    assert s["difference_rail_exit_speed_m_s"] is None
    assert (
        compare_flight_log(dict(flight, status="truncated"), record)["summary"][
            "landing_error_m"
        ]
        is None
    )


def test_does_not_cross_first_separation_or_use_upper_peak(result):
    flight = result["flight"]
    f = dict(
        flight,
        events=[*flight["events"], dict(event="stage_1_separation", time_s=0.8)],
        summary=dict(
            flight["summary"],
            primary_apogee_m=90.0,
            primary_apogee_time_s=3.0,
            apogee_m=500.0,
        ),
    )
    log = compare_flight_log(f, read_flight_log(CSV))
    assert log["summary"]["simulated_apogee_m"] == 90.0
    assert (
        max(r["time_s"] for r in log["aligned"])
        < 0.8 - log["summary"]["simulation_trigger_s"]
    )


def test_short_ascent_has_no_fake_peak(result):
    record = read_flight_log(CSV)
    record["data"] = {key: values[:95] for key, values in record["data"].items()}
    record["observed"] = {}
    check = compare_flight_log(result["flight"], record)
    assert check["summary"]["difference_apogee_m"] is None
    assert check["warnings"]
    with pytest.raises(ProjectError, match="六自由度"):
        compare_flight_log({"samples": [{}]}, record)


@pytest.mark.parametrize(
    ("key", "value", "expected"),
    [
        ("time_s", "0", "递增.*数据行 1 到 2"),
        ("omega_z_rad_s", "nan", "无效"),
        ("altitude_m", "inf", "无效"),
        ("specific_force_x_m_s2", "", "无效"),
        ("landing_east_m", "19", "同时提供"),
        ("rail_exit_speed_m_s", "-4", "不能为负"),
    ],
)
def test_invalid_samples(tmp_path, key, value, expected):
    p = tmp_path / "日志.csv"
    with p.open("w", encoding="gb18030", newline="") as f:
        w = csv.DictWriter(
            f, fieldnames=(*REQUIRED, "landing_east_m", "rail_exit_speed_m_s")
        )
        w.writeheader()
        for i in range(4):
            d = dict.fromkeys(REQUIRED, 0.0)
            d["time_s"] = i
            if i == 1:
                d[key] = value
            w.writerow(d)
    with pytest.raises(ProjectError, match=expected):
        read_flight_log(p)


def test_missing_units_and_spikes(tmp_path):
    p = tmp_path / "bad.csv"
    p.write_text("time_s,altitude_m,gyro_deg_s\n0,0,1\n1,1,2\n2,3,1\n")
    with pytest.raises(ProjectError, match="缺少列"):
        read_flight_log(p)
    t = np.arange(6)
    assert trigger_index(t, np.array([0, 40, 0, 35, 34, 33]), "实测") == 3
    for a in ([0, 40, 0, 40, 40, 0], [25] * 6):
        with pytest.raises(ProjectError):
            trigger_index(t, np.array(a), "实测")


def test_report_escapes_source_and_exports_aligned_series(tmp_path, result):
    from rocket.report import export_report

    copy = attach_log(result, CSV)
    copy["flight_log"]["source_name"] = "<script>bad()</script>.csv"
    html = export_report(copy, tmp_path).read_text(encoding="utf-8")
    assert (
        "主段飞控核对" in html
        and "&lt;script&gt;" in html
        and "<script>bad()" not in html
    )
    assert (tmp_path / "flight_log.png").stat().st_size > 1000
    with (tmp_path / "flight_log.csv").open(encoding="utf-8-sig", newline="") as stream:
        assert (
            len(list(csv.DictReader(stream)))
            == copy["flight_log"]["summary"]["samples"]
        )


@pytest.mark.parametrize("gap_after", [2, 3, 4])
def test_trigger_cannot_span_a_clock_gap(gap_after):
    t = np.arange(9, dtype=float)
    t[gap_after+1:] += 25
    a = np.array([10, 10, 10, 45, 45, 44, 44, 45, 45])
    with pytest.raises(ProjectError, match="无法对时"):
        trigger_index(t, a, "实测")


def test_late_gap_does_not_invalidate_an_earlier_trigger():
    t = np.arange(9, dtype=float)
    t[7:] += 25
    a = np.array([10, 10, 10, 45, 45, 44, 44, 45, 45])
    assert trigger_index(t, a, "实测") == 3
