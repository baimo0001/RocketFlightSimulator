"""NDRT continuation, fixed areas, forward sensor and a held-out descent."""

import csv
from dataclasses import replace
import json
import os
from pathlib import Path

import numpy as np
import pytest

from rocket.accelerator import Point
from tools.public_flight_validation import fixture
from tools.research.ndrt_opening import TRIGGER
from tools.research.ndrt_recovery import raven, source_audit
from tools.research.ndrt_response import Case, Replay, pre_slope, pulse_limit

STEM = Path("validation/development/v31/ndrt_response")
DATA = json.loads(STEM.with_suffix(".json").read_bytes())
MODELS = DATA["models"]
NATIVE = pytest.mark.skipif(
    Point is None or os.getenv("NEBULA_PURE_PYTHON") == "1",
    reason="Uses the native NDRT baseline",
)


def test_slope_excludes_trigger_and_all_later_samples():
    t, z, _ = raven()
    t0 = DATA["trigger_s"]
    z[t >= t0] = np.nan
    v = pre_slope(t, z, t0, 5)
    assert v["last_s"] < t0 and v["n"] == 100
    assert v["down_m_s"] == pytest.approx(24.400375, abs=1e-5)
    assert v == pytest.approx(DATA["pretrigger"]["5"])
    assert DATA["sources"] == source_audit()
    assert (
        DATA["measured_vertical_wind_m_s"]
        is DATA["calibrated_lag_s"]
        is DATA["measured_fill_s"]
        is None
    )
    assert "w" not in DATA["weather_variables"]


def test_forward_lag_anchor_and_conditional_limit():
    p = Case(20, 1, 4, lag_s=0.25)
    z, down, e, n, h = p.initial(2, 3)
    assert h == TRIGGER and (z - h) / p.lag_s == -down
    assert (e, n) == (2, 3)
    assert replace(p, lag_s=0).initial(2, 3)[0] == TRIGGER
    for arg in (dict(lag_s=-0.1), dict(down_m_s=0), dict(wind_up_m_s=np.nan)):
        with pytest.raises(ValueError):
            replace(p, **arg)
    # Perfect recovery at a known bounded input attains the conditional limit.
    t = np.arange(0, 0.5, 0.05)
    y = TRIGGER - 75 * np.exp(-t / 0.22)
    assert pulse_limit(t, y, t[0], t[-1])["max_lag_s"] == pytest.approx(0.22)
    assert (
        DATA["pulse_fits"][0]["tau_s"]
        < DATA["conditional_lag_limits"][0]["max_lag_s"]
        < MODELS["lag_free"]["parameters"]["lag_s"]
    )


def test_archived_readings_reconcile_before_scoring_the_tail():
    with STEM.with_suffix(".csv").open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    fit = [x for x in rows if x["subset"] == "fit"]
    assert len(fit) == DATA["fit_samples"] == 140
    assert sum(x["subset"] == "pulse" for x in rows) == 15
    cutoff = DATA["observed_s"]["50"][0]
    assert all(
        (float(x["raven_s"]) > cutoff) == (x["subset"] == "held_out") for x in rows
    )
    for name, model in MODELS.items():
        if "fit" in model:
            assert model["fit"]["last_s"] < cutoff
            assert model["fit"]["n"] <= len(fit)
            assert not {"down_m_s", "offset_m"} & set(model["fit"]["free"])
        if name + "_m" in rows[0]:
            err = np.array(
                [float(x[name + "_m"]) - float(x["raven_agl_m"]) for x in fit]
            )
            assert np.sqrt(np.mean(err**2)) == pytest.approx(
                model["height_rmse_m"], abs=1e-6
            )
        resid = model["residual_s"]
        assert resid["50-45"] + resid["45-40"] == pytest.approx(resid["50-40"])
        for k, v in model["predicted_s"].items():
            assert v - DATA["measured_s"][k] == pytest.approx(resid[k])
    assert DATA["tail"]["slope_windows"]["50-40"]["n"] == 29
    assert DATA["tail"]["bracket_duration_s"] == pytest.approx([1.4, 1.5])
    assert all(40.3 < x["knot_m"][0] < 40.5 for x in DATA["tail"]["breaks"].values())


@NATIVE
def test_continuation_matches_previous_native_replay_and_wind_sign():
    r = Replay()
    for name in ("previous", "speed", "pulse_lag", "short_0"):
        saved = MODELS[name]
        case = Case(**saved["parameters"])
        fresh, readings = r.score(case)
        assert fresh["predicted_s"] == pytest.approx(saved["predicted_s"], abs=1e-4)
        if case.lag_s == 0:
            np.testing.assert_allclose(readings[:, 0], readings[:, 4], atol=1e-9)
        if name == "previous":
            native, _ = r.b.score(r.b.opening(case.taut_s, case.fill_s))
            for key in ("167.64-80", "80-50", "50-40", "40-25"):
                assert fresh["predicted_s"][key] == pytest.approx(
                    native["durations_s"][key], abs=1e-4
                )
    h = [
        r.trace(replace(r.nominal, wind_up_m_s=w), [0, 1, 4])[-1, 4] for w in (-1, 0, 1)
    ]
    assert h[0] < h[1] < h[2]
    assert r.b.base["recovery"] == fixture("ndrt")[0]["recovery"]
    assert r.main.inflation_time_s == 0
    assert r.total_main == pytest.approx(16.05249294)
    assert r.drogue == pytest.approx(0.43779526)


@NATIVE
def test_holdout_and_pulse_cannot_change_fit_or_enter_sensor_state():
    r = Replay()
    r.b.z[~r.training] = np.nan
    for name, start in (
        ("speed", r.nominal),
        ("pulse_lag", replace(r.nominal, lag_s=r.lag)),
    ):
        fitted, info = r.fit(start)
        assert info["n"] == 140
        assert fitted.fill_s == pytest.approx(
            MODELS[name]["parameters"]["fill_s"], abs=0.002
        )


@NATIVE
def test_posthoc_counterfactual_starts_at_model_50m_and_keeps_next_interval():
    r = Replay()
    p = Case(**MODELS["speed"]["parameters"])
    row, _ = r.score(p)
    result = r.diagnose(p, row)
    assert result["frozen_fraction_50_40_error_s"] > 0.3
    assert result["local_wind_50_40_error_s"] == pytest.approx(0, abs=1e-5)
    assert result["local_wind_up_m_s"] < -1.8
    assert result["sustained_local_wind_40_25_error_s"] < -1.2
    assert p.wind_up_m_s == 0
