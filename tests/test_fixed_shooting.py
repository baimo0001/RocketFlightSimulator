"""V2 locator, mesh restart and convergence protocol regressions."""

import math
import unittest
from unittest.mock import patch

import numpy as np

from rocket import fixed
from rocket.accelerator import Point
from rocket.environment import flow_numbers
from rocket.kernel import _Flight
from tools.research.mesh_shooting import inputs, position_check


def marker(level, direction=1):
    def event(t, y):
        return y[0] - level

    event.direction = direction
    return event


def polynomial(times, initial):
    """Exact step for y' = 5t^4. A cubic interpolant cannot represent the solution."""
    y = np.array(initial) + (times**5 - times[0] ** 5)[:, None]
    f = (5 * times**4)[:, None]
    return y, f


class Shooting(unittest.TestCase):
    def test_root_uses_one_step_state_and_derivative(self):
        times = np.array([0.0, 1.0, 2.0])
        states, slopes = polynomial(times, [0.0])
        events = [marker(0.75**5), marker(0.25**5), marker(0.1**5, -1), marker(1.5**5)]
        calls = []

        def advance(ts, y):
            calls.append(ts[0])
            return polynomial(ts, y)

        i, n, t, y, f = fixed.first_root(events, times, states, slopes, advance)
        self.assertEqual((i, n), (0, 1))
        self.assertTrue(calls and all(x == times[0] for x in calls))
        self.assertAlmostEqual(t, 0.25, places=14)
        self.assertAlmostEqual(y[0], 0.25**5, places=14)
        self.assertAlmostEqual(f[0], 5 * 0.25**4, places=14)
        self.assertIsNone(
            fixed.first_root([marker(-1)], times, states, slopes, advance)
        )

    def test_exact_endpoints_and_tied_events(self):
        times = np.array([1.0, 2.0])
        states, slopes = polynomial(times, [1.0])

        def reject(*args):
            self.fail("An exact endpoint must not trigger a zero-width step")

        for index, level in enumerate((1.0, 32.0)):
            root = fixed.first_root(
                [marker(level), marker(level)], times, states, slopes, reject
            )
            self.assertEqual(root[:3], (0, 0, times[index]))
            np.testing.assert_equal(root[3], states[index])

    def test_friction_blend_selection_and_existing_knots(self):
        times = np.array([0.0, 1.0, 2.0])
        states, slopes = polynomial(times, [0.0])
        for mach, expected in ((0.8, 0.75), (0.9, 0.25), (1.2, 0.25)):

            def signals(point, ts, ys, m=mach):
                return np.column_stack((ts - 0.75, ts - 0.25, np.full(len(ts), m)))

            switch = fixed._friction_root(
                signals, None, times, states, slopes, polynomial, 3
            )
            self.assertEqual(switch[1], expected)

        def on_knot(point, ts, ys):
            return np.column_stack((ts - 1.0, ts - 1.0, ts * 0))

        self.assertIsNone(
            fixed._friction_root(on_knot, None, times, states, slopes, polynomial, 3)
        )

    def test_interpolated_midpoint_is_only_a_screen(self):
        # The cubic estimate of t**5 at t=0.5 is negative. Shooting rejects it.
        def signals(point, ts, ys):
            return np.column_stack((ys[:, 0] + 0.01, np.ones(len(ts)), ts * 0))

        times = np.array([0.0, 1.0])
        y, f = polynomial(times, [0.0])
        self.assertIsNone(
            fixed._friction_root(signals, None, times, y, f, polynomial, 2)
        )

    def test_order_floor_and_counterexamples(self):
        self.assertFalse(position_check([3e-6, 2e-6, 1e-6])["below_floor"])
        self.assertTrue(position_check([3e-6, 2e-6, 9e-7])["below_floor"])
        self.assertEqual(position_check([3e-8, 4e-8, 5e-8])["nondecreasing_levels"], [])
        self.assertEqual(
            position_check([1e-7, 1e-6, 2e-6])["nondecreasing_levels"], [2, 4]
        )
        for invalid in ([1e-8, 2e-8], [1, math.nan, 3], [-1.0, 2.0, 3.0]):
            with self.assertRaises(ValueError):
                position_check(invalid)


@unittest.skipUnless(Point, "compiled extension required")
class CompiledShooting(unittest.TestCase):
    def test_switch_before_event_remains_a_continuous_node(self):
        # Separate switches in the same block. A terminal event between the
        # two must preempt the second and discard the unaccepted suffix.
        def signals(point, ts, ys):
            return np.column_stack(
                ((ts - 0.125) * (ts - 1.75), np.ones(len(ts)), ts * 0)
            )

        times = np.array([0.0, 1.0, 2.0])
        switches = []
        with patch("rocket._point.friction_signals", signals):
            t, states, slopes, root = fixed._block(
                None, times, [0.0], [marker(1.5**5)], polynomial, lambda: None, switches
            )
        np.testing.assert_allclose(t, [0.0, 0.125, 1.0, 1.5], rtol=0, atol=1e-14)
        np.testing.assert_allclose(states[:, 0], t**5)
        np.testing.assert_allclose(slopes[:, 0], 5 * t**4)
        self.assertEqual(len(switches), 1)
        self.assertAlmostEqual(root[2], 1.5, places=14)

    def test_two_switches_inside_one_cell(self):
        def signals(point, ts, ys):
            return np.column_stack(((ts - 0.2) * (ts - 0.51), np.ones(len(ts)), ts * 0))

        for terminal, expected in ((0.9, [0.2, 0.51]), (0.45, [0.2]), (0.1, [])):
            with (
                self.subTest(terminal=terminal),
                patch("rocket._point.friction_signals", signals),
            ):
                switches = []
                t, y, _, _ = fixed._block(
                    None,
                    np.array([0.0, 1.0]),
                    [0.0],
                    [marker(terminal**5)],
                    polynomial,
                    lambda: None,
                    switches,
                )
                np.testing.assert_allclose(switches, expected, atol=1e-14, rtol=0)
                knots = sorted(
                    [0.0, *expected, terminal] + ([0.5] if terminal > 0.5 else [])
                )
                np.testing.assert_allclose(t, knots, atol=1e-14)
                np.testing.assert_allclose(y[:, 0], t**5, atol=1e-14)

    def test_low_margin_critical_reynolds_nodes(self):
        from rocket._point import friction_signals

        p, m, env, _ = inputs(100)
        run = _Flight(
            p,
            m,
            dict(env, skip_risk=True, fixed_mesh=True),
            None,
            None,
            None,
            False,
            False,
            False,
        )
        point = run.fast.__self__
        expected = math.exp(
            (1 / math.sqrt(0.032 * run.dynamics.aero.roughness_ratio**0.2) + 5.6) / 1.5
        )
        nodes = []
        solve = fixed.solve

        def checked(*args, **kwargs):
            sol = solve(*args, **kwargs)
            self.assertTrue(np.all(np.diff(sol.t) > 0))
            for t in sol.friction_nodes_s:
                j = np.searchsorted(sol.t, t)
                self.assertEqual(sol.t[j], t)
                y = sol.y[:, j]
                air = run.models.atmosphere.at(run.launch["altitude_m"] + y[2])
                speed = run.fast(t, y, True)["speed"]
                _, re = flow_numbers(air, speed, run.dynamics.aero.length)
                self.assertAlmostEqual(re, expected, delta=1e-5)
                nodes.append(args[6])
                self.assertLess(
                    abs(friction_signals(point, np.array([t]), y[None, :])[0, 0]), 1e-14
                )
            return sol

        with patch.object(fixed, "solve", checked):
            result = run.result(run.advance(False), None)
        self.assertEqual(nodes, ["rail", "coast"])
        self.assertEqual(result["friction_nodes"], 2)
        self.assertEqual(result["status"], "landed")
        self.assertEqual(result["solver_id"], "fixed-DOP853")
        self.assertTrue(result["state_dependent"])
        self.assertLessEqual(
            result["summary"]["max_rotation_step_period_fraction"], 0.05
        )

    def test_native_friction_uses_local_wind_and_air(self):
        from rocket._point import friction_signals

        p, m, env, _ = inputs(304007)
        run = _Flight(p, m, env, None, None, None, False, False, False)
        ts = np.array([0.123, 0.25, 0.99, 1.2, 2.8])
        ys = np.zeros((len(ts), 12))
        ys[:, 2] = [0.0, 7.0, 300.0, 11000.0, 19000.0]
        ys[:, 3] = [0.0, 10.0, 90.0, 310.0, 440.0]
        values = friction_signals(run.fast.__self__, ts, ys)
        rough = 0.032 * run.dynamics.aero.roughness_ratio**0.2
        for t, y, row in zip(ts, ys, values, strict=True):
            detail = run.dynamics.evaluate(t, y, False, True)
            mach = detail["mach"]
            smooth = 1 / (1.5 * math.log(max(1e4, detail["reynolds"])) - 5.6) ** 2
            np.testing.assert_allclose(
                row,
                [
                    smooth - rough,
                    smooth / (1 + 0.15 * mach**2) ** 0.58
                    - rough / (1 + 0.18 * mach**2),
                    mach,
                ],
                rtol=1e-12,
                atol=1e-15,
            )


class ArchivedEvidence(unittest.TestCase):
    def read(self, name):
        import json
        from tools.ci.fixed_gust import ROOT, PROTOCOL
        from tools.rules_dataset import digest

        data = json.loads((ROOT / (name + ".json")).read_bytes())
        self.assertEqual(data["protocol"], PROTOCOL)
        self.assertEqual(data["rows_sha256"], digest(data["rows"]))
        return data

    def test_legacy_orders_and_shooting_counterexample(self):
        (row,) = self.read("shooting_100")["rows"]
        self.assertEqual(row["index"], 100)
        self.assertFalse(row["shooting_only"]["inserted_nodes"])
        self.assertEqual(len(row["shooting_and_friction"]["inserted_nodes"]), 6)
        for name in (
            "hermite",
            "shooting_only",
            "friction_only",
            "shooting_and_friction",
        ):
            experiment = row[name]
            self.assertTrue(experiment["exploratory_legacy_order"])
            for metric, order in experiment["observed_order"].items():
                a = experiment["h_vs_half"][metric]
                b = experiment["half_vs_quarter"][metric]
                if min(a, b) <= 1e-12:
                    self.assertIsNone(order)
                else:
                    self.assertAlmostEqual(math.log2(a / b), order, places=13)
        self.assertLess(row["hermite"]["observed_order"]["position_m"], 0)
        self.assertLess(row["shooting_only"]["observed_order"]["position_m"], 0)

    def test_positions_threshold_and_input_identity(self):
        from tools.ci.fixed_gust import adaptive, project
        from tools.research.mesh_shooting import INDICES
        from tools.rules_dataset import digest
        from rocket.numerics import with_preset

        rows = self.read("low_margin")["rows"]
        self.assertEqual([r["index"] for r in rows], list(INDICES))
        for j, row in enumerate(rows):
            p = project(row["index"])
            self.assertTrue(row["gust"])
            self.assertEqual(row["project_hash"], digest(p))
            self.assertEqual(row["body_hash"], digest(p["body"]))
            self.assertAlmostEqual(row["target_margin_cal"], 0.1 + 0.04 * j)
            values = [e["position_m"] for e in row["against_adaptive"]]
            check = position_check(values)
            self.assertEqual(row["position_check"], check)
            if check["below_floor"]:
                self.assertIsNone(row["observed_order"]["position_m"])
            self.assertFalse(row["exploratory_legacy_order"])
            for f, r in zip(row["flights"], (1, 2, 4, 0), strict=True):
                self.assertEqual(f["refine"], r)
                self.assertEqual(f["status"], "landed")
                self.assertEqual(f["events"], row["flights"][0]["events"])
                self.assertEqual(f["calc_path"], "compiled")
                self.assertEqual(f["state_dependent"], bool(r))
                self.assertEqual(f["solver_id"], "fixed-DOP853" if r else "DOP853")
                q = with_preset(p, "fixed") if r else adaptive(p)
                self.assertEqual(f["solver_hash"], digest(q))

    def test_adaptive_120_and_localization(self):
        import json
        from tools.ci.fixed_platform import BASELINE, LIVE_BASELINE
        from tools.research.mesh_endpoint import scores, delta

        source = self.read("adaptive_120")
        a, b = [
            json.loads(path.read_bytes())["rows"] for path in (BASELINE, LIVE_BASELINE)
        ]
        summary = scores(source["rows"], a, b)
        for name in ("v1", "v2"):
            for metric, stats in summary[name].items():
                for key, value in stats.items():
                    self.assertAlmostEqual(
                        source["summary"][name][metric][key], value, places=12
                    )
        records = self.read("endpoint")["rows"]
        self.assertEqual(
            [(r["index"], r["wind"]["mode"]) for r in records],
            [(i, mode) for i in (35, 98, 46) for mode in ("power", "constant")],
        )
        for record in records:
            cases = record["runs"]
            for row in cases.values():
                for field, base in (
                    ("from_hermite", "hermite"),
                    ("from_adaptive", "adaptive"),
                ):
                    for k, v in delta(cases[base], row).items():
                        self.assertAlmostEqual(row[field][k], v, places=12)

    def test_reference_sensitivity_is_a_separate_control(self):
        archive = self.read("low_margin")
        extra = self.read("reference_check")
        self.assertTrue(extra["post_hoc"])
        self.assertEqual(extra["primary_sha256"], archive["rows_sha256"])
        worst = max(
            archive["rows"],
            key=lambda row: max(e["position_m"] for e in row["against_adaptive"]),
        )
        self.assertEqual(extra["index"], worst["index"])
        self.assertEqual(extra["refinement"], [1, 2, 4, 8])
        self.assertEqual(
            [(r["method"], r["rtol"]) for r in extra["rows"]],
            [("DOP853", 1e-10), ("DOP853", 1e-12), ("RK45", 1e-12)],
        )
        np.testing.assert_allclose(
            extra["rows"][0]["fixed_errors_m"][:3],
            [e["position_m"] for e in worst["against_adaptive"]],
            atol=1e-13,
            rtol=1e-8,
        )
