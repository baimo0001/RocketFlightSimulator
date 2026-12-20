"""The OpenRocket recheck retains the original paired design and both timing verdicts."""

from copy import deepcopy
import unittest

import numpy as np

from tools.research import gust_external as review


class GustExternal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.observations, cls.report = review.load(review.DATA)

    def test_original_and_repeated_openrocket_scores(self):
        self.assertEqual((self.report["configurations"], self.report["trials"]), (60, 120))
        self.assertEqual(self.report["historical"]["duration_pass"], 83)
        for source, comparison in self.report["comparisons"].items():
            with self.subTest(source=source):
                score = comparison["current"]
                self.assertAlmostEqual(score["vector_p95_pct"], 1.00784030066, places=9)
                self.assertTrue(score["checks"]["vector_p95_pct"])
                self.assertTrue(score["checks"]["vector_max_pct"])
                self.assertFalse(score["checks"]["duration"])
                self.assertFalse(comparison["post_hoc_matched"]["passed"])
        self.assertEqual(self.report["comparisons"]["frozen"]["current"]["duration_pass"], 66)

    def test_preceding_commit_and_independent_time_integration(self):
        prior = self.report["prior_development"]
        self.assertEqual(prior["frozen"]["duration_pass"], 66)
        self.assertLess(prior["max_change_m"], 0.00004)
        control = self.report["same_entry_vs_dop853_tight"]
        self.assertLess(control["dop853"]["max_m"], 1e-8)
        self.assertLess(control["new"]["p95_m"], control["old"]["p95_m"])
        self.assertEqual(control["improved_xy"], 114)

    def test_reject_mismatched_reference_and_backend(self):
        raw = deepcopy(self.observations)
        raw["external"]["repeat_1"]["rows"][1]["properties_sha256"] = "different"
        with self.assertRaisesRegex(ValueError, "matching checks"):
            review.summarize(raw)
        raw = deepcopy(self.observations)
        raw["local"][0]["solver_id"] = "fixed-DOP853"
        with self.assertRaisesRegex(ValueError, "solver mismatch"):
            review.summarize(raw)

    def test_vector_error_includes_crosswind_and_duration_is_strict(self):
        app = dict(east_m=0.0, north_m=3.0, apogee_m=12.0, t_dep=3.0, t_land=9.0)
        ref = dict(
            reference=dict(east_m=4.0, north_m=0.0, apogee_m=12.0),
            events=dict(GROUND_HIT=14.0, RECOVERY_DEVICE_DEPLOYMENT=8.0),
        )
        row = review.errors(app, ref, 0.0)
        self.assertEqual(row["vector_pct"], 125.0)
        self.assertEqual(row["descent_abs_s"], 0.0)
        row.update(id="edge", descent_abs_s=0.05)
        self.assertFalse(review.score([row], self.report["limits"])["checks"]["duration"])
        limit = self.report["matched_p95_limit_s"]
        self.assertTrue(review.matched_passes(0.05, limit))
        self.assertFalse(review.matched_passes(np.nextafter(0.05, np.inf), limit))
        self.assertFalse(review.matched_passes(float("nan"), limit))

    def test_segmented_adaptive_control_restarts_at_wind_knots(self):
        def rhs(t, y):
            return [y[3], y[4], y[5], 0.0, 0.0, -2.0]

        end = review.adaptive_descent(
            rhs, 0.1, 8.0, np.array([1.0, 2.0, 9.0, 2.0, 3.0, 0.0]), 0.25, 1e-10
        )
        np.testing.assert_allclose(end, [7.0, 11.0, 3.1], rtol=0, atol=1e-12)
