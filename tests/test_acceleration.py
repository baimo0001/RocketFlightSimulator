"""Backend contract tests, including cases outside the historical fast path."""

import os
import unittest
from unittest.mock import patch

import numpy as np

from rocket.accelerator import Point, bind
from rocket.desktop_jobs import Comparison
from rocket.dynamics import FlightDynamics
from rocket.fixed import mesh
from rocket.kernel import integrate_flight
from rocket.model_sensitivity import evaluate
from rocket.models import build_models
from rocket.motor import build_motor
from rocket.numerics import with_preset
from rocket.project import default_project
from rocket.recovery23 import descent


class Acceleration(unittest.TestCase):
    def test_presets_are_local(self):
        p = default_project()
        fast = with_preset(p, "fast")
        self.assertEqual(with_preset(fast, "reference"), p)
        self.assertEqual(fast["solver"]["rtol"], 1.0e-5)
        self.assertEqual(fast["attitude"]["max_step_s"], 0.02)
        self.assertEqual(p["solver"]["rtol"], 1.0e-7)
        self.assertIs(with_preset(p, "project"), p)

    def test_grid_seams_and_step_limit(self):
        ts = mesh(0.013, 2.08, 0.007, 0.1)
        self.assertTrue(np.max(np.diff(ts)) < 0.007000000001)
        self.assertTrue(np.all(np.isin(np.arange(1, 21) * 0.1, ts)))

    @unittest.skipUnless(Point, "optional Cython extension")
    def test_native_providers(self):
        rng = np.random.default_rng(98)
        for i in range(12):
            p = default_project()
            p["body"].update(
                drag_model="geometry" if i % 2 else "constant",
                nose_shape=("conical", "parabolic", "ellipsoid")[i % 3],
                fin_profile=("square", "airfoil", "rounded")[i % 3],
            )
            p["wind"].update(
                mode=("power", "table", "constant")[i % 3],
                speed_m_s=3.0,
                gust_enabled=i < 9,
                table=[[0.0, 1.0, 3.0], [30.0, 4.0, 2.0], [500.0, 2.0, 0.0]],
            )
            p["recovery"]["main"]["enabled"] = True
            p["attitude"]["physics"] = "standard" if i < 6 else "openrocket23"
            if i % 4 == 1:
                p["motor"]["curve"] = [[0, 0, 0.025], [0.25, 22, 0.019], [1.3, 16, 0.002], [1.5, 0, 0]]
            env = dict(thrust_factor=0.97, mass_factor=1.02, cg_shift_m=0.002)
            d = FlightDynamics(p, build_motor(p), env, build_models(p, env), (0.0, 0.0, 1.0), {})
            fast = bind(d, False)
            self.assertIsNotNone(fast)
            with patch.dict(os.environ, NEBULA_PURE_PYTHON="1"):
                self.assertIsNone(bind(d, False))
            for t in [0.0, 0.05, 0.22, 1.3, 1.5, 1.50001, 2.0, 2.23, 2.5, 3.0]:
                if t >= 2.0:
                    d.deployments.update(primary=2.0, main=2.2)
                y = rng.normal(size=12)
                y[2] *= 300.0
                y[3:6] *= 280.0
                np.testing.assert_allclose(fast(t, y), d.evaluate(t, y), rtol=1e-10, atol=1e-10)
                a, b = fast(t, y, True), d.evaluate(t, y, False, True)
                np.testing.assert_allclose(a["mass"], b["mass"], rtol=1e-12)
                for key in ("alpha", "q", "speed", "mach", "cda"):
                    self.assertAlmostEqual(a[key], b[key], delta=1e-8)
                self.assertAlmostEqual(a["coefficients"].axial, b["coefficients"].axial, delta=1e-10)
                if not d.deployments:
                    self.assertAlmostEqual(a["natural_frequency"], b["natural_frequency"], delta=1e-6)

    @unittest.skipUnless(Point, "optional Cython extension")
    def test_fixed_mesh_does_not_call_solve_ivp(self):
        p = default_project()
        p["wind"].update(speed_m_s=5.0, gust_enabled=True)
        motor = build_motor(p)
        with patch("rocket.kernel.solve_ivp", side_effect=AssertionError):
            f = integrate_flight(p, motor, dict(skip_risk=True, fixed_mesh=True))
        self.assertEqual(f["status"], "landed")
        self.assertEqual(f["samples"][-1]["altitude_m"], 0.0)
        self.assertLessEqual(f["summary"]["max_rotation_step_period_fraction"], 0.05)

    def test_split_comparison(self):
        from concurrent.futures import Future

        p = default_project()
        motor = build_motor(p)
        nominal = integrate_flight(p, motor, {"skip_risk": True}, retain_samples=False)
        expected = evaluate(p, motor, {}, nominal)
        a, b = Future(), Future()
        both = Comparison([a, b])
        a.set_result(evaluate(p, motor, {}, nominal, comparison="profile"))
        self.assertFalse(both.done())
        b.set_result(evaluate(p, motor, {}, nominal, comparison="damping"))
        self.assertTrue(both.done())
        self.assertEqual(both.result(), expected)

    def test_step_trace_is_observational(self):
        def rhs(t, y):
            return *y[3:6], 0.0, 0.0, -2.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0

        args = (
            rhs,
            0.0,
            10.0,
            np.array([0.0, 0.0, 9.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0]),
            ["landing"],
            lambda: None,
        )
        trace = []
        x, y = descent(*args), descent(*args, trace=trace)
        self.assertEqual(x.y.tobytes(), y.y.tobytes())
        self.assertEqual(len(trace), x.nfev)
        self.assertEqual(trace[-1]["branch"], "landing")
