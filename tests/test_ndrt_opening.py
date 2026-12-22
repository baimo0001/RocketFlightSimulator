"""NDRT main opening, same clock shift, common final areas and masked fit."""

from copy import deepcopy
import csv
import json
import os
from pathlib import Path

import numpy as np
import pytest

from rocket.accelerator import Point
from rocket.recovery import RecoverySystem
from tools.public_flight_validation import fixture
from tools.research.ndrt_opening import Comparison, LOWER, Opening, UPPER
from tools.research.ndrt_recovery import source_audit


ARCHIVE = Path("validation/development/v31/ndrt_opening")
DATA = json.loads(ARCHIVE.with_suffix(".json").read_bytes())
NATIVE = pytest.mark.skipif(
    Point is None or os.getenv("NEBULA_PURE_PYTHON") == "1",
    reason="Uses the native NDRT baseline",
)


def test_stages_are_causal_and_keep_the_two_public_areas():
    base = fixture("ndrt")[0]
    frozen = deepcopy(base)
    law = Opening(0.25, 0.75, 4.0)
    assert law.events(60.0) == dict(eject=60.25, taut=61.0, full=65.0)
    system = RecoverySystem(law.project(base)["recovery"])
    assert not system.replace_drogue
    deployed = dict(primary=-40.0, main=law.taut_s)
    for x, stage, fraction in [
        (0, "before_ejection", 0),
        (0.25, "line_payout", 0),
        (1, "inflating", 0),
        (2, "inflating", 0.15625),
        (3, "inflating", 0.5),
        (5, "full", 1),
        (10, "full", 1),
    ]:
        assert law.phase(x) == stage
        assert system.cd_area_at(x, deployed) == pytest.approx(
            0.43779526194023805 + 16.052492937808733 * fraction
        )
    # Moving the hypothetical ejection while keeping the line stretch
    # time cannot alter any other inputs or the trajectory.
    assert law.project(base) == Opening(0.5, 0.5, 4).project(base)
    assert Opening(0.25, 0.75, 0).phase(1.0) == "full"
    assert Opening(0.25, 0.75, 0).project(base) == base == frozen
    for invalid in [(-1, 0, 1), (0, -1, 1), (0, 1, float("inf")), (1, 0, np.nan)]:
        with pytest.raises(ValueError):
            Opening(*invalid)


def test_upper_fit_does_not_see_lower_record_or_pressure_pulse():
    # Synthetic raw heights, with an impossible jump and a held-out lower tail.
    probe = Comparison.__new__(Comparison)
    probe.eject = 0.25
    probe.original = Opening(0.25, 0.75, 0.0)
    probe.t = probe.query = np.arange(8.0)
    probe.upper = probe.t <= 4
    probe.lower = ~probe.upper
    probe.valid = probe.t != 2
    probe.z = 150 - probe.t * 8
    probe.z[~(probe.upper & probe.valid)] = -1000.0
    probe.fly = lambda law, t: 150 - t * law.fill_s
    law, info = probe.fit("ramp", upper_only=True)
    assert info["n"] == 4
    assert law.fill_s == pytest.approx(8.0)


def test_archive_reconciles_raw_samples_and_independent_interval_errors():
    assert DATA["sources"] == source_audit()
    assert (
        DATA["measured_eject_s"]
        is DATA["measured_taut_s"]
        is DATA["measured_full_s"]
        is None
    )
    with ARCHIVE.with_suffix(".csv").open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    subsets = np.array([r["subset"] for r in rows])
    upper, lower = subsets == "upper", subsets == "lower"
    assert (upper.sum(), lower.sum(), (subsets == "pulse").sum()) == (62, 78, 15)
    for key, model in DATA["models"].items():
        errors = np.array(
            [float(row[key + "_m"]) - float(row["raven_agl_m"]) for row in rows]
        )
        for name, keep in [
            ("upper", upper),
            ("lower", lower),
            ("combined", upper | lower),
        ]:
            assert model["height_rmse_m"][name] == pytest.approx(
                np.sqrt(np.mean(errors[keep] ** 2)), abs=1e-6
            )
        for span in (UPPER, LOWER):
            assert model["residual_s"][span] == pytest.approx(
                model["durations_s"][span] - DATA["measured_s"][span]
            )
    models = DATA["models"]
    for kind in ("step", "ramp", "free"):
        assert models[kind + "_upper"]["fit"]["n"] == 62
        assert models[kind + "_joint"]["fit"]["n"] == 140
    assert models["step_match_upper"]["residual_s"][LOWER] > 2.6
    assert models["step_match_lower"]["residual_s"][UPPER] < -0.7
    for span in (UPPER, LOWER):
        assert abs(models["match_both"]["residual_s"][span]) < 1e-5
    assert all(
        abs(case["upper_residual_s"]) < 1e-5 for case in DATA["matched_upper_profile"]
    )


@NATIVE
def test_upper_only_prediction_and_joint_replay():
    experiment = Comparison()
    for kind in ("step", "ramp"):
        law, _ = experiment.fit(kind, upper_only=True)
        fresh, _ = experiment.score(law)
        assert fresh["residual_s"] == pytest.approx(
            DATA["models"][kind + "_upper"]["residual_s"], abs=0.005
        )
    for name in ("published", "step_joint", "ramp_joint", "free_joint", "match_both"):
        saved = DATA["models"][name]
        stages = saved["stages_s"]
        fresh, _ = experiment.score(
            experiment.opening(stages["trigger_to_taut"], stages["taut_to_full"])
        )
        assert fresh["height_rmse_m"] == pytest.approx(
            saved["height_rmse_m"], abs=1.0e-4
        )
        assert fresh["durations_s"] == pytest.approx(saved["durations_s"], abs=1.0e-4)
    assert experiment.base["recovery"] == fixture("ndrt")[0]["recovery"]
