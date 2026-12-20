"""Opt-in contract, fallback, telemetry and frozen comparison checks."""

from copy import deepcopy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from rocket.accelerator import Point
from rocket.dispersion import run_dispersion, validate_config
from rocket.kernel import integrate_flight
from rocket.models import build_models
from rocket.motor import build_motor
from rocket.numerics import with_preset
from rocket.project import default_project, load_project, save_project, validate_project
from tools.ci import fixed_gust as study
from tools.rules_dataset import digest


def flight(p, **options):
    return integrate_flight(
        p, build_motor(p), {"skip_risk": True}, retain_samples=False, **options
    )


class FixedPreset(unittest.TestCase):
    def test_opt_in_persists_and_can_be_turned_off(self):
        p = default_project()
        fixed = with_preset(p, "fixed")
        self.assertEqual(fixed["solver"]["method"], "fixed-DOP853")
        self.assertEqual(fixed["attitude"]["max_step_s"], 0.02)
        self.assertEqual(p["solver"]["method"], "LSODA")
        self.assertIs(with_preset(fixed, "project"), fixed)
        self.assertEqual(with_preset(fixed, "fast"), with_preset(p, "fast"))
        self.assertEqual(with_preset(fixed, "reference"), p)
        self.assertEqual(validate_config()["numerical_preset"], "project")
        self.assertEqual(validate_config()["sampling"], "random")
        validate_project(fixed)
        with TemporaryDirectory() as d:
            path = Path(d) / "preset.json"
            save_project(fixed, path)
            self.assertEqual(load_project(path), fixed)

    def test_python_custom_and_non_b_fall_back(self):
        p = with_preset(default_project(), "fixed")
        with patch.dict(os.environ, NEBULA_PURE_PYTHON="1"):
            a = flight(p)
        b = flight(p, models=build_models(p, {}))
        p["attitude"]["mode"] = "A"
        c = flight(p)
        for f in (a, b, c):
            self.assertEqual((f["calc_path"], f["solver_id"]), ("python", "LSODA"))
            self.assertTrue(f["fixed_fallback"])
            self.assertFalse(f["state_dependent"])
            self.assertEqual(f["friction_nodes"], 0)
        self.assertEqual(p["solver"]["method"], "fixed-DOP853")

    def test_compatibility_and_legacy_use_actual_solvers(self):
        for mode, solver in (
            ("openrocket23", "LSODA+descent23"),
            ("legacy16", "LSODA"),
        ):
            p = with_preset(default_project(), "fixed")
            p["attitude"]["physics"] = mode
            f = flight(p)
            self.assertTrue(f["fixed_fallback"])
            self.assertEqual(f["solver_id"], solver)
            self.assertFalse(f["state_dependent"])

    @unittest.skipUnless(Point, "optional extension")
    def test_spawn_reports_per_trial_choice_and_fallback(self):
        p = default_project()
        config = dict(
            numerical_preset="fixed",
            trials=4,
            workers=2,
            auto_stop=False,
            sampling="sobol",
        )
        for mode, expected in (
            ("standard", "fixed-DOP853"),
            ("openrocket23", "LSODA+descent23"),
        ):
            p["attitude"]["physics"] = mode
            trials = run_dispersion(p, config)["trials"]
            self.assertEqual(len(trials), 4)
            for row in trials:
                self.assertEqual(row["solver_id"], expected)
                self.assertEqual(row["state_dependent"], mode == "standard")
                self.assertEqual(row["fixed_fallback"], mode != "standard")
                self.assertIsInstance(row["period_caps"], int)
                self.assertIn("frequency_adjacent_discontinuity", row)


class FrozenGust(unittest.TestCase):
    def test_input_integrity_and_no_backend_substitution(self):
        original = json.loads(study.REFERENCE.read_bytes())
        self.assertEqual(len(study.reference_rows()), 300)
        for field, value in (
            ("solver_id", "LSODA"),
            ("calc_path", "python"),
            ("project_hash", "x"),
            ("index", 303001),
            ("times_s", [0.0]),
        ):
            data = deepcopy(original)
            data["rows"][0][field] = value
            data["rows_sha256"] = digest(data["rows"])
            with self.assertRaises(ValueError):
                study.validate(data, "macOS-arm64", True)

    def test_exact_limits_and_decision_changes(self):
        a = json.loads(study.REFERENCE.read_bytes())["rows"][0]
        a.update(xy=[0.0, 0.0], apogee_m=0.0)
        self.assertTrue(study.difference(a, dict(a, apogee_m=0.001))["passed"])
        for edit in (
            {"xy": [0.001, 0.0]},
            {"apogee_m": 0.00101},
            {"events": list(reversed(a["events"]))},
            {"times_s": [0.002, *a["times_s"][1:]]},
            {"flags": {}},
            {"decisions": {}},
            {"status": "truncated", "xy": None},
        ):
            self.assertFalse(study.difference(a, a | edit)["passed"])
