from copy import deepcopy
import json
import numpy as np
import pytest

from rocket.flight_log import read_flight_log, compare_flight_log, FORCES
from rocket.flight_log_report import _diagnosis
from rocket.pipeline import run_project
from rocket.project import load_project
from tools.ci.v42_science import DEMO, report


@pytest.fixture(scope="module")
def fixture():
    return run_project(load_project(DEMO), compare_models=False)[
        "flight"
    ], read_flight_log(DEMO.with_name("合成飞控.csv"))


def test_h3_h4():
    data = report()
    assert data["passed"], [r for r in data["H4"] if not r["passed"]]
    assert len(data["H3"]) == 4 and len(data["H4"]) == 48


def test_zero_offset_and_presentation(fixture):
    f, r = fixture
    d = compare_flight_log(f, r)["diagnosis"]
    assert d["status"] == "ok" and abs(d["equivalent_gap_pct"]) < 0.01
    assert not d["power_deficit"] and not d["disturbance"]
    assert d["measured_burnout_s"] == pytest.approx(1.48, abs=0.001)
    assert abs(d["cda_difference_pct"]) < 0.01
    assert "无法单独区分" in _diagnosis(d)
    json.dumps(d, allow_nan=False)


@pytest.mark.parametrize(
    "kind,reason",
    [
        ("pad", "1 g"),
        ("saturated", "饱和"),
        ("gyro", "量程"),
        ("gap", "丢帧"),
        ("short", "静止"),
        ("pressure", "气压"),
        ("separation", "分离"),
    ],
)
def test_poor_data_never_give_a_diagnosis(fixture, kind, reason):
    f, raw = fixture
    r = deepcopy(raw)
    d = r["data"]
    if kind == "pad":
        d[FORCES[2]][:19] = 0
    if kind == "saturated":
        d[FORCES[2]][5 + 30 : 43] = 120.0
    if kind == "gyro":
        r["observed"]["gyro_limit_rad_s"] = 1.0
    if kind == "gap":
        r["data"] = {k: np.delete(x, 51) for k, x in d.items()}
    if kind == "short":
        r["data"] = {k: x[23:] for k, x in d.items()}
    if kind == "pressure":
        d["pressure_pa"] = np.ones_like(d["time_s"])
    if kind == "separation":
        f = dict(f, events=[*f["events"], dict(event="stage_1_separation", time_s=1.0)])
    log = compare_flight_log(f, r)
    assert log["summary"]["measured_apogee_m"] is not None
    diagnosis = log["diagnosis"]
    assert diagnosis["status"] == "unavailable"
    assert reason in _diagnosis(diagnosis) and "power_deficit" not in diagnosis


def test_lateral_warning(fixture):
    f, r = fixture
    r = deepcopy(r)
    r["data"][FORCES[1]][30:95] = 9.0
    d = compare_flight_log(f, r)["diagnosis"]
    assert d["disturbance"] and "偏心" in _diagnosis(d)


def test_shipped_injection_is_visible_and_reproducible():
    project = load_project(DEMO.with_name("误差分解示例.json"))
    flight = run_project(project, compare_models=False)["flight"]
    record = read_flight_log(DEMO.with_name("合成偏差.csv"))
    d = compare_flight_log(flight, record, project=project)["diagnosis"]
    assert d["pressure_available"] and not d["unknown_limits"]
    assert d["status"] == "ok" and d["power_deficit"]
    assert d["equivalent_gap_pct"] == pytest.approx(19.65, abs=0.02)
    assert d["cda_difference_pct"] == pytest.approx(26.26, abs=0.02)
    for side in ("measured", "simulated"):
        assert d[f"{side}_vertical_delta_v_m_s"] == pytest.approx(
            d[f"{side}_axial_integral_m_s"] - 9.80665 * d[f"{side}_burnout_s"]
        )
    html = _diagnosis(d)
    assert "近竖直速度增量" in html and "等效阻力面积" in html
