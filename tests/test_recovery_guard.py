"""Regression coverage for the instantaneous deployment failures in 1e1a05e."""

from copy import deepcopy
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from rocket.accelerator import Point
from rocket.fixed import UnsafeFixedStep, check_recovery_step, solve
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.numerics import with_preset
from rocket.project import ProjectError, default_project
from rocket.spatial import simulate_spatial
from tools.ci.recovery_grid import case, compare, reference, regression


class Guard(unittest.TestCase):
    def test_full_area_bound_includes_equality(self):
        info = dict(speed=2.0, q=2.0, mass=SimpleNamespace(mass_kg=1.0))
        point = SimpleNamespace(point=lambda *args: info)
        check_recovery_step(point, 0.0, None, 0.02, 25.0)
        with self.assertRaises(UnsafeFixedStep):
            check_recovery_step(point, 0.0, None, 0.02, 25.01)

    @unittest.skipUnless(Point, "Requires compiled fixed-grid solver")
    def test_nonfinite_before_event_search(self):
        for where in (0, 1):

            def invalid(nodes, *args, where=where):
                data = np.zeros((2, len(nodes), 12))
                data[where, -1, 0] = np.nan
                return data

            with self.assertRaises(UnsafeFixedStep):
                solve(
                    SimpleNamespace(steps=invalid),
                    0.0,
                    1.0,
                    np.zeros(12),
                    [],
                    False,
                    "descent",
                    0.02,
                    None,
                    lambda: None,
                )

    @unittest.skipUnless(Point, "Requires compiled fixed-grid solver")
    def test_all_four_burnout_cases_replay_from_ignition(self):
        for area, status in (
            (0.8, "landed"),
            (1.2, "landed"),
            (0.5, "landed"),
            (50.0, "truncated"),
        ):
            with self.subTest(area=area):
                p = regression(area)
                before = deepcopy(p)
                r = compare(p)
                self.assertTrue(r["fallback"] and r["passed"], r)
                self.assertEqual(r["status"], status)
                self.assertEqual(p, before)

    @unittest.skipUnless(Point, "Requires compiled fixed-grid solver")
    def test_second_chute_and_unsampled_trial(self):
        for kind in ("replace", "add"):
            p = with_preset(case(0.22, 75.0, 0.96, 0.0, kind), "fixed")
            p["recovery"]["area_m2"] = 0.01
            row = simulate_spatial(p, build_motor(p), {})
            self.assertTrue(row["fixed_fallback"])
            self.assertEqual(row["solver_id"], "LSODA")
            self.assertFalse(row["state_dependent"])
            self.assertIsNotNone(row["main_deployment_time_s"])
            self.assertNotIn("grid_check", row)
            self.assertTrue(any("回退 LSODA" in w for w in row["warnings"]))

    @unittest.skipUnless(Point, "Requires compiled fixed-grid solver")
    def test_retry_once_without_swallowing_cancellation_or_strict_runs(self):
        p = with_preset(default_project(), "fixed")
        motor = build_motor(p)
        normal = integrate_flight(p, motor, retain_samples=False)
        self.assertFalse(normal["fixed_fallback"])
        self.assertEqual(normal["solver_id"], "fixed-DOP853")
        with patch(
            "rocket.fixed.solve", side_effect=UnsafeFixedStep("非有限状态")
        ) as bad:
            fallback = integrate_flight(p, motor, retain_samples=False)
            self.assertEqual(bad.call_count, 1)
            self.assertEqual(fallback["events"], reference(p, motor)["events"])
            self.assertTrue(fallback["fixed_fallback"])
            with self.assertRaises(UnsafeFixedStep):
                integrate_flight(p, motor, {"fixed_mesh": True})
        cancel = Event()

        def stop(*args, **kwargs):
            cancel.set()
            raise UnsafeFixedStep("非有限状态")

        with (
            patch("rocket.fixed.solve", side_effect=stop),
            patch("rocket.kernel.solve_ivp") as adaptive,
        ):
            with self.assertRaisesRegex(ProjectError, "取消"):
                integrate_flight(p, motor, cancel=cancel)
            adaptive.assert_not_called()
