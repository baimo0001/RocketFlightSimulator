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
