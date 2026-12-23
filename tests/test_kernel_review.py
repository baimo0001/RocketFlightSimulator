import os
import unittest
from unittest.mock import patch

from rocket.accelerator import Point
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.project import default_project
from rocket.spatial import simulate_spatial


class Provenance(unittest.TestCase):
    def test_last_period_retry_makes_progress_without_loosening_the_cap(self):
        from rocket.kernel import _refine_step
        from rocket.project import ProjectError

        self.assertEqual(_refine_step(.01, .009, 14), .009)
        self.assertEqual(_refine_step(.01, .009, 15), .005)
        self.assertEqual(_refine_step(.01, .003, 15), .003)
        with self.assertRaises(ProjectError):
            _refine_step(.01, .009, 16)

    @unittest.skipUnless(Point, "optional Cython extension")
    def test_gust_reference_near_period_boundary(self):
        from tools.ci.fixed_gust import adaptive, project

        p = adaptive(project(1_011_776))
        f = integrate_flight(p, build_motor(p), dict(skip_risk=True), retain_samples=False)
        self.assertEqual((f["status"], f["solver_id"]), ("landed", "DOP853"))
        self.assertLessEqual(f["summary"]["max_rotation_step_period_fraction"], .05)

    @unittest.skipUnless(Point, "optional Cython extension")
    def test_default_uses_compiled_path(self):
        project = default_project()
        motor = build_motor(project)
        flight = simulate_spatial(project, motor, {})
        self.assertEqual((flight["calc_path"], flight["solver_id"]), ("compiled", "LSODA"))
        self.assertGreaterEqual(flight["period_retries"], 0)
        with patch.dict(os.environ, NEBULA_PURE_PYTHON="1"):
            self.assertEqual(simulate_spatial(project, motor, {})["calc_path"], "python")
        project["attitude"]["thrust_offset_east_m"] = 0.0001
        self.assertEqual(simulate_spatial(project, motor, {})["calc_path"], "python")

    @unittest.skipUnless(Point, "optional Cython extension")
    def test_actual_solvers(self):
        p = default_project()
        m = build_motor(p)
        p["solver"]["method"] = "RK45"
        f = integrate_flight(p, m, dict(skip_risk=True, fixed_mesh=True), retain_samples=False)
        self.assertEqual(f["solver_id"], "fixed-DOP853")
        p["attitude"]["physics"] = "openrocket23"
        f = integrate_flight(p, m, dict(skip_risk=True), retain_samples=False)
        self.assertEqual(f["solver_id"], "RK45+descent23")
        p["solver"]["max_time_s"] = 0.01
        f = integrate_flight(p, m, dict(skip_risk=True), retain_samples=False)
        self.assertNotIn("descent23", f["solver_id"])

    @unittest.skipUnless(Point, "optional Cython extension")
    def test_apogee_delay_at_strict_boundary(self):
        from tools.verify_mesh import settings

        _, project, motor, env = settings(12)
        for delay in (2.0, 2.0 + 1.0e-10):
            project["recovery"]["delay_s"] = delay
            f = integrate_flight(
                project, motor, dict(env, skip_risk=True, fixed_mesh=True), retain_samples=False
            )
            self.assertEqual(f["summary"]["deployment_apogee_offset_s"], delay)
            self.assertEqual(
                "deployment_timing_warning" in f["assessment"]["launch_flags"], delay > 2.0
            )

    def test_platform_contracts(self):
        import json
        from tools.ci.compatibility import INDICES, REFERENCE
        from tools.ci.fixed_platform import BASELINE, compare

        self.assertEqual(
            INDICES[:90], [r["index"] for r in json.loads(REFERENCE.read_text())["rows"]]
        )
        self.assertTrue(INDICES[90] >= 1000 and len(INDICES) == 600)
        ref = json.loads(BASELINE.read_text())["rows"]
        rows = json.loads(BASELINE.read_text())["rows"]
        self.assertFalse(compare(ref, rows)["violations"])
        rows[1]["times_s"][-1] += 0.0011
        self.assertEqual(compare(ref, rows)["violations"], [1])
        rows[2]["project_hash"] = "unrelated"
        with self.assertRaises(ValueError):
            compare(ref, rows)

    def test_extended_cohort_preserves_hard_checks(self):
        from tools.ci.compatibility import INDICES, paired

        rows = [
            dict(
                index=i,
                project_hash=str(i),
                status="landed",
                order=["deployment", "landing"],
                solver_id="LSODA+descent23",
                calc_path="compiled",
                apogee_m=50.0,
                time_s=15.0,
                xy=[0.0, 0.0],
            )
            for i in INDICES
        ]
        comparison = [dict(r) for r in rows]
        comparison[400]["xy"] = [3.0, 0.0]
        stats = paired(rows, comparison)
        self.assertFalse(stats["all_600"]["within_candidate"])
        self.assertEqual(stats["new_510"]["horizontal_m"]["n"], 510)
        comparison[400]["order"] = ["landing"]
        with self.assertRaises(ValueError):
            paired(rows, comparison)

    def test_diagnostic_comparison_detects_flips_and_missing_values(self):
        from copy import deepcopy
        from tools.verify_diagnostics import compare, snapshot

        p = default_project()
        a = snapshot(
            integrate_flight(p, build_motor(p), dict(skip_risk=True), retain_samples=False)
        )
        b = deepcopy(a)
        b["flags"]["scope_flags"].append("extra")
        b["decisions"]["alpha_gt_10"] = not b["decisions"]["alpha_gt_10"]
        b["metrics"]["max_mach"] = None
        summary = compare([dict(index=9, reference=a, fast=b)], "fast")
        self.assertEqual(summary["flag_set_agreement"], 0.0)
        self.assertEqual(summary["decision_flips"]["alpha_gt_10"], 1)
        self.assertEqual(summary["missing_value_changes"], {"max_mach": [9]})
