"""Regression for propagation of last-bit input changes into the recovery clock."""

import json
import math
from pathlib import Path
import unittest

import numpy as np

from rocket.recovery23 import descent
from tools.rules_dataset import digest
from tools.v2_invariants import fixture
from tools.v2_step_trace import model


class GustDescent(unittest.TestCase):
    def test_perturbed_entry_does_not_move_landing_by_a_millimetre(self):
        cases = json.loads(Path("validation/development/review/descent_entries.json").read_bytes())
        i, entry = cases[0]["index"], cases[0]["entry"]
        dyn, end = model(dict(index=i, entry=entry, project_hash=digest(fixture(i))))
        y = np.array([*entry[1:], 0.0, 0.0, 1.0, 0.0, 0.0, 0.0])
        results = []
        for dz in (0.0, 4e-7):
            state = y.copy()
            state[2] += dz
            result = descent(
                dyn.evaluate,
                entry[0],
                end,
                state,
                ["landing"],
                lambda: None,
                gust_step_s=dyn.models.wind.step,
                max_step_s=0.04,
            )
            results.append(result)
            self.assertEqual(result.t_events[0], [result.t[-1]])
            self.assertEqual(result.y[2, -1], 0.0)
            self.assertLessEqual(np.diff(result.t).max(), 0.04 + 1e-12)
            knots = np.arange(math.ceil(entry[0] / 0.1), math.ceil(result.t[-1] / 0.1)) * 0.1
            self.assertTrue(np.isin(knots, result.t).all())
        a, b = results
        self.assertLess(math.dist(a.y[:2, -1], b.y[:2, -1]), 0.001)
        self.assertLess(abs(a.t[-1] - b.t[-1]), 0.001)

    def test_knot_roundoff_and_truncation(self):
        def rhs(t, y):
            return [*y[3:6], 0.0, 0.0, -2.0]

        initial = np.array([0.0, 0.0, 9.0, 1.0, 0.0, 0.0])
        for start in (0.3, 0.1 * 3, np.nextafter(0.3, 1.0)):
            r = descent(
                rhs,
                start,
                0.52,
                initial,
                ["landing"],
                lambda: None,
                gust_step_s=0.1,
                max_step_s=0.03,
            )
            self.assertTrue(np.all(np.diff(r.t) > 0.0))
            self.assertEqual(r.t[-1], 0.52)
            self.assertEqual(r.t_events, [[]])
            np.testing.assert_allclose(r.sol(r.t), r.y, atol=1e-12)
            np.testing.assert_allclose(r.y[2], 9.0 - (r.t - start) ** 2, atol=1e-12)

    def test_unchanged_calm_and_sampled_wind_override(self):
        from unittest.mock import patch
        from rocket.kernel import integrate_flight
        from rocket.motor import build_motor

        project = fixture(3)
        project["wind"].update(gust_enabled=False, gust_step_s=0.075)
        project["solver"]["max_step_s"] = 0.018
        motor = build_motor(project)
        records = []

        def observed(rhs, start, end, state, names, cancel, **options):
            sol = descent(rhs, start, end, state, names, cancel, **options)
            original = descent(rhs, start, end, state, names, cancel)
            records.append((options, sol, original))
            return sol

        with patch("rocket.recovery23.descent", observed):
            for sigma in (0.0, 0.5):
                f = integrate_flight(
                    project, motor, dict(skip_risk=True, gust_sigma_m_s=sigma), retain_samples=False
                )
                self.assertEqual(f["status"], "landed")
                self.assertEqual(f["solver_id"], "LSODA+descent23")
        self.assertEqual(len(records), 2)
        calm, gust = records
        self.assertIsNone(calm[0]["gust_step_s"])
        np.testing.assert_array_equal(calm[1].t, calm[2].t)
        np.testing.assert_array_equal(calm[1].y, calm[2].y)
        self.assertEqual(gust[0], dict(gust_step_s=0.075, max_step_s=0.018))
        self.assertLessEqual(max(np.diff(gust[1].t)), 0.018 + 1e-12)
        self.assertGreater(max(np.diff(gust[2].t)), 0.075)

    def test_shorter_than_controller_minimum_and_cancel(self):
        state = np.array([0.0, 0.0, 12.0, 0.0, 0.0, -1.0])

        def force(t, y):
            return [*y[3:6], 0.0, 0.0, 0.0]

        args = (force, 0.0, 0.012, state, ["landing"])
        sol = descent(*args, lambda: None, gust_step_s=0.01, max_step_s=0.0004)
        self.assertLessEqual(np.max(np.diff(sol.t)), 0.0004 + 1.0e-15)
        self.assertIn(0.01, sol.t)

        def cancel():
            raise InterruptedError("cancelled")

        with self.assertRaises(InterruptedError):
            descent(*args, cancel, gust_step_s=0.1)
