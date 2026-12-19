import unittest

import numpy as np

from rocket.dispersion import sample_inputs, checkpoint, validate_config
from rocket.dispersion_profile import profile_trial
from rocket.dispersion_stats import radial_contour, landing_population
from rocket.project import default_project, ProjectError


class Sampling(unittest.TestCase):
    def test_sobol_prefix_bounds_and_checkpoint(self):
        c = dict(sampling="sobol", seed=3, trials=512)
        a = sample_inputs(c)
        self.assertEqual(a, sample_inputs(dict(c, trials=1024))[:512])
        self.assertNotEqual(a, sample_inputs(dict(c, seed=4)))
        self.assertTrue(all(r["wind_speed_m_s"] >= 0 for r in a))
        self.assertEqual([n for n in range(1, 1050) if checkpoint(n, c)], [256, 512, 1024])
        with self.assertRaises(ProjectError):
            validate_config(dict(c, trials=1000))

    def test_correlated_profile(self):
        p = default_project()
        p["montecarlo"] = validate_config(dict(profile_sigma_m_s=0.5, seed=5))
        env = sample_inputs(dict(trials=1))[0]
        q, applied = profile_trial(p, env, 1)
        self.assertNotIn("wind_east_m_s", applied)
        self.assertEqual(q["wind"]["mode"], "table")
        self.assertEqual(p["wind"]["mode"], "power")
        self.assertEqual(q, profile_trial(p, env, 1)[0])
        self.assertNotEqual(q, profile_trial(p, env, 2)[0])

    def test_contours_and_qmc_disclaimers(self):
        points = np.random.default_rng(2).normal(size=(1200, 2))
        data = radial_contour(points, 42, draws=20)
        self.assertEqual(data, radial_contour(points, 42, draws=20))
        self.assertTrue(all(r["high_m"] >= r["low_m"] for r in data["sectors"]))
        self.assertIsNone(radial_contour(points[:10], 1))
        rows = [dict(east_m=x, north_m=y) for x, y in points]
        pop = landing_population(
            rows, dict(sampling="sobol", risk_zones=[dict(east_m=0.0, north_m=0.0, radius_m=1.0)])
        )
        self.assertFalse(pop["ellipse"]["predictive"])
        self.assertIsNone(pop["risks"][0]["ci95_high"])
