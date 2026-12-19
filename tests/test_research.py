"""Analytic checks for optional inference and sensitivity tools."""

import unittest

import numpy as np
from scipy.special import ndtri

from rocket.project import default_project
from tools.research.dispersion_effects import jansen, importance, design, environments
from tools.research.posterior import infer, residual_model
from rocket.dispersion import validate_config


class Research(unittest.TestCase):
    def test_jansen_additive_interaction_and_constant(self):
        def toy(u):
            x, y = (u - 0.5).T
            return np.column_stack((x + 2 * y, x * y, np.ones_like(x)))

        data = jansen(toy, ["x", "y"], 4096, 123)
        self.assertEqual(data["evaluations"], 16384)
        for name, share in [("x", 0.2), ("y", 0.8)]:
            effect = data["indices"][name]
            self.assertAlmostEqual(effect["east_m"]["first"], share, delta=0.005)
            self.assertAlmostEqual(effect["east_m"]["total"], share, delta=0.005)
            self.assertAlmostEqual(effect["north_m"]["first"], 0.0, delta=0.01)
            self.assertAlmostEqual(effect["north_m"]["total"], 1.0, delta=0.01)
            self.assertIsNone(effect["radius_m"])

    def test_weighted_tail_and_zero_hits(self):
        def toy(u):
            x = ndtri(u[:, 0])
            return np.column_stack((x, np.zeros_like(x), abs(x)))

        zone = dict(east_m=4.0, north_m=0.0, radius_m=1.0)
        data = importance(toy, ["x"], 30000, 123, {"x": 3.0}, zone)
        self.assertAlmostEqual(data["probability"], 0.0013496, delta=0.00008)
        self.assertAlmostEqual(data["mean_weight"], 1.0, delta=0.02)
        self.assertGreater(data["proposal_hits"], 6000)
        empty = importance(toy, ["x"], 50, 123, {"x": 3.0}, dict(zone, east_m=99.0))
        self.assertIsNone(empty["standard_error"])

    def test_design_repeats_all_stochastic_dimensions(self):
        config = validate_config(dict(profile_sigma_m_s=0.4, damping_uncertainty=True))
        p = default_project()
        p["wind"]["gust_enabled"] = True
        specs, names = design(p, config)
        self.assertEqual(names[-3:], ["gust_seed", "aero_damping", "profile_seed"])
        draws = np.full((2, len(names)), 0.5)
        a, b = environments(draws, specs, names)
        self.assertEqual(a, b)

    def test_linear_posterior_matches_conjugate_solution(self):
        obs = np.array([1.0, -1.0, 0.6])
        model = (lambda x: x - obs, np.zeros(3), np.ones(3), np.full(3, -12.0), np.full(3, 12.0))
        report, chains = infer(model, draws=2000, warmup=200, points=3)
        np.testing.assert_allclose(report["map"], obs / 2, atol=1.0e-6)
        np.testing.assert_allclose(report["mle"], obs, atol=1.0e-6)
        np.testing.assert_allclose(chains.mean(axis=(0, 1)), obs / 2, atol=0.1)
        np.testing.assert_allclose(chains.std(axis=(0, 1)), np.sqrt(0.5), atol=0.08)
        for values in report["profiles"].values():
            np.testing.assert_allclose([v["delta_chi2"] for v in values], [4.0, 0.0, 4.0], atol=1.0e-6)

    def test_holdout_cannot_be_used_for_fitting(self):
        with self.assertRaisesRegex(ValueError, "validation"):
            residual_model(default_project(), dict(tier="T2", role="validation"), {})
