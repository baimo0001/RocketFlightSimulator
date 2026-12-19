import os
import unittest
from unittest.mock import patch

from rocket.accelerator import Point
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.project import default_project
from rocket.spatial import simulate_spatial


class Provenance(unittest.TestCase):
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
