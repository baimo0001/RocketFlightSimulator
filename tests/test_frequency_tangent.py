"""The modal diagnostic must never differentiate through a jump in pitch."""

import math
from types import SimpleNamespace
import unittest

import numpy as np

from rocket.accelerator import Point
from rocket.attitude import AngularLoads
from rocket.compatibility import ReferenceLoads
from rocket.dynamics import FlightDynamics
from rocket.kernel import integrate_flight
from rocket.models import build_models
from rocket.motor import build_motor
from rocket.project import default_project


def compatible(lift=1.8):
    return ReferenceLoads(
        ((2.0, 0.1), (7.0, 0.7)),
        SimpleNamespace(lift_scale=lift, planform_cp_m=0.55),
    )


def project(physics="openrocket23"):
    p = default_project()
    p["attitude"]["physics"] = physics
    p["wind"].update(mode="constant", speed_m_s=0.0, gust_enabled=False)
    return p


class Tangents(unittest.TestCase):
    def test_analytic_slopes_away_from_switches(self):
        for variant in (
            "both",
            "moment",
            "force",
            "static_cp",
            "nose_sine",
            "fin_cap",
            "compat",
        ):
            model = (
                compatible()
                if variant == "compat"
                else AngularLoads(((2.0, 0.1), (7.0, 0.7)), 1.8, 0.55, variant)
            )
            for mach in (0.012, 0.05, 0.4):
                model.mach = mach
                for a in (-0.23, 0.01, 0.25, 0.5, 0.785, 0.79, 1.7, 2.95):
                    h = 1.0e-7
                    diff = (
                        model.load(a + h, 0.0, 0.4)[2] - model.load(a - h, 0.0, 0.4)[2]
                    ) / (2 * h)
                    r = model.tangent(a, 0.4, 20.0, 0.1, 0.2)
                    self.assertAlmostEqual(
                        r.stiffness_nm_rad, 20.0 * diff, delta=2.0e-7
                    )
                    self.assertEqual(r.damping_nms_rad, 0.2)
                    if r.stiffness_nm_rad <= 0.0:
                        self.assertIsNone(r.damping_ratio)

    def test_low_speed_jump_stays_in_load_but_not_in_slope(self):
        cut = math.pi / 4
        for lift in (
            1.8,
            12.0,
        ):  # The signed right limit dominates once, then the left.
            model = compatible(lift)
            model.mach = 0.012
            gate = (0.012 / 0.05) ** 2
            # Independent one-sided slopes at the jump, with the fin already capped.
            body = 2 * (0.1 - 0.4) / math.sqrt(2)
            side = lift * (0.55 - 0.4)
            limits = body + side, body + side * gate
            expected = max(limits, key=abs)
            for shift in (-0.9e-6, 0.0, 0.9e-6):
                self.assertTrue(model.adjacent_discontinuity(cut + shift))
                r = model.tangent(cut + shift, 0.4, 20.0, 0.1, 0.2)
                self.assertAlmostEqual(r.stiffness_nm_rad, 20.0 * expected)
                self.assertAlmostEqual(
                    r.natural_frequency_rad_s, math.sqrt(200.0 * abs(expected))
                )
            jump = (
                model.load(cut, 0.0, 0.4)[2]
                - model.load(math.nextafter(cut, math.inf), 0.0, 0.4)[2]
            )
            self.assertAlmostEqual(jump, side * (1.0 - gate) / 2.0)
            self.assertFalse(model.adjacent_discontinuity(cut + 1.1e-6))
            model.mach = 0.05
            self.assertFalse(model.adjacent_discontinuity(cut))
            self.assertAlmostEqual(model.pitch_slope(cut, 0.4), limits[0])

    def test_compatibility_fin_cap_uses_active_branch(self):
        a = math.radians(20.0)
        model = compatible()
        jump = model.pitch_slope(a, 0.4) - model.pitch_slope(
            math.nextafter(a, math.inf), 0.4
        )
        self.assertAlmostEqual(jump, 7.0 * (0.7 - 0.4))
        self.assertFalse(model.adjacent_discontinuity(a))

    def test_summary_tracks_accepted_rotational_nodes_only(self):
        for physics in ("openrocket23", "standard"):
            p = project(physics)
            p["solver"]["max_time_s"] = 0.002
            f = integrate_flight(
                p,
                build_motor(p),
                dict(skip_risk=True),
                retain_samples=False,
                initial_state=[
                    0.0,
                    0.0,
                    2.0,
                    3.0,
                    0.0,
                    3.0,
                    0.0,
                    0.0,
                    1.0,
                    0.0,
                    0.0,
                    0.0,
                ],
            )
            s = f["summary"]
            self.assertEqual(
                s["frequency_adjacent_discontinuity"], physics == "openrocket23"
            )
            self.assertLessEqual(s["max_rotation_step_period_fraction"], 0.05)

    @unittest.skipUnless(Point, "optional Cython extension")
    def test_both_backends_match_near_boundary_without_changing_rhs(self):
        for physics in ("openrocket23", "standard"):
            p = project(physics)
            d = FlightDynamics(
                p, build_motor(p), {}, build_models(p), (0.0, 0.0, 1.0), {}
            )
            fast = Point(d).point
            for speed in (4.0, 40.0):
                for shift in (-2.0e-6, -0.5e-6, 0.0, 0.5e-6, 2.0e-6):
                    a = math.pi / 4 + shift
                    y = np.array(
                        [
                            0.0,
                            0.0,
                            2.0,
                            speed * math.sin(a),
                            0.0,
                            speed * math.cos(a),
                            0.0,
                            0.0,
                            1.0,
                            0.1,
                            0.2,
                            0.0,
                        ]
                    )
                    expected = (
                        physics == "openrocket23"
                        and speed < 10.0
                        and abs(shift) < 1.0e-6
                    )
                    before = fast(0.1, y)
                    py, native = d.evaluate(0.1, y, details=True), fast(0.1, y, True)
                    for detail in (py, native):
                        self.assertIs(
                            detail["frequency_adjacent_discontinuity"], expected
                        )
                    self.assertAlmostEqual(
                        py["natural_frequency"], native["natural_frequency"], places=11
                    )
                    self.assertEqual(before, fast(0.1, y))
                    np.testing.assert_allclose(
                        before, py["derivative"], rtol=1.0e-10, atol=1.0e-10
                    )
                    self.assertFalse(
                        d.evaluate(0.1, y, True, True)[
                            "frequency_adjacent_discontinuity"
                        ]
                    )
            d.deployments["primary"] = 0.05
            y[3:6] = [3.0, 0.0, 3.0]
            self.assertFalse(fast(0.1, y, True)["frequency_adjacent_discontinuity"])
            self.assertFalse(
                d.evaluate(0.1, y, details=True)["frequency_adjacent_discontinuity"]
            )
