"""Production comparisons must preserve the nominal trajectories and the input stream."""

import csv
from copy import deepcopy
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from rocket import grid_check as grid
from rocket.accelerator import Point
from rocket.dispersion import run_dispersion
from rocket.model_sensitivity import (
    annotate,
    evaluate,
    pair,
    short_rail_power,
    summary_lines,
)
from rocket.notice_rates import by_angle, channels, flags
from rocket.numerics import with_preset
from rocket.project import default_project, ProjectError
from rocket.wind import ProfileWind


def native_enabled():
    return Point is not None and os.environ.get("NEBULA_PURE_PYTHON") != "1"


def flight(x=0.0, h=0.0, t=0.0):
    return dict(
        status="landed",
        calc_path="compiled",
        solver_id=grid.METHOD,
        fixed_fallback=False,
        east_m=x,
        north_m=0.0,
        summary=dict(apogee_m=h),
        events=[dict(event="landing", time_s=t)],
    )


class NearGround(unittest.TestCase):
    def test_scope_and_paired_mean_only(self):
        p = default_project()
        p["launch"]["rail_length_m"] = 0.5
        self.assertFalse(short_rail_power(p, {}))
        p["launch"]["rail_length_m"] = 0.4999
        self.assertTrue(short_rail_power(p, {}))
        self.assertFalse(short_rail_power(p, dict(wind_shear_exponent=0.0)))
        for mode in ("table", "constant"):
            self.assertFalse(
                short_rail_power(dict(p, wind=dict(p["wind"], mode=mode)), {})
            )
        params = dict(east_m_s=3.0, north_m_s=-2.0, gust_sigma_m_s=0.5, seed=41)
        a, b = ProfileWind(**params), ProfileWind(**params, ramp_height_m=0.3)
        self.assertEqual(a.gusts, b.gusts)
        for z in (-1.0, 0.0, 0.3, 10.0):
            self.assertEqual(
                a.velocity(0.04, (0.0, 0.0, z)), b.velocity(0.04, (0.0, 0.0, z))
            )
        self.assertAlmostEqual(
            b.velocity(0.0, (0.0, 0.0, 0.15))[0] - b.gusts[0][0],
            1.5 * (0.3 / 10) ** 0.14,
        )

    def test_preserves_realization_and_sampled_damping(self):
        p = default_project()
        p["launch"]["rail_length_m"] = 0.0
        env = dict(
            wind_shear_exponent=0.3,
            wind_east_m_s=1.0,
            gust_seed=13,
            aero_damping="reference",
        )
        saved = deepcopy((p, env))
        with patch(
            "rocket.model_sensitivity.integrate_flight", return_value=flight(7.0, 100.0)
        ) as integrate:
            result = evaluate(
                p, object(), env, flight(1.0, 100.0), comparison="near_ground"
            )
        self.assertEqual(integrate.call_count, 1)
        self.assertEqual(
            integrate.call_args.args[2], dict(env, skip_risk=True, mean_wind_ramp_m=0.3)
        )
        self.assertEqual((p, env), saved)
        self.assertEqual(result["near_ground"]["distance_m"], 6.0)
        self.assertTrue(flags(result)["any"])
        self.assertEqual(
            channels(by_angle([(0.0, result)]))["near_ground_position"],
            "近地风 · 二维位置",
        )

    def test_inapplicable_and_failed_pairs_have_distinct_meanings(self):
        f = flight(h=100.0)
        f.update(
            assessment=dict(
                rules=[], scope_flags=[], profile_notice="", model_valid=True
            ),
            warnings=[],
        )
        base = pair(f, f)
        original = dict(profile=base, damping=base)
        self.assertEqual(
            annotate(f, original)["assessment"]["model_sensitivity"], "low"
        )
        ok = dict(original, near_ground=pair(f, flight(3.0, 100.0)))
        a = annotate(f, ok)["assessment"]
        self.assertEqual(a["model_sensitivity"], "low")
        self.assertTrue(
            any("近地风" in line and "3 m" in line for line in summary_lines(a))
        )
        partial = dict(original, near_ground=None)
        a = annotate(f, partial)["assessment"]
        self.assertIsNone(flags(partial)["any"])
        self.assertEqual(a["model_sensitivity"], "unassessed")
        self.assertTrue(a["model_valid"])
        self.assertNotIn("near_ground_distance_m", a)
        self.assertIn("未取得可比较的落点", "".join(summary_lines(a)))

    def test_background_comparison_preserves_35_and_matches_the_ramp_archive(self):
        from rocket.desktop_jobs import FlightWorkers
        from rocket.pipeline import run_project
        from tools.verify_fixed import fixed_project
        from tools.research.wind_ramp import read, DATA, run_at
        import math

        p = with_preset(fixed_project(35), "fixed")
        baseline = next(r for r in read(DATA / "wind.json.gz") if r["index"] == 35)
        f = run_project(p, compare_models=False)["flight"]
        workers = FlightWorkers()
        try:
            pairs = workers.comparison(p, f).result()
        finally:
            workers.close()
        self.assertEqual(set(pairs), {"profile", "damping", "near_ground"})
        xy = [f["east_m"], f["north_m"]]
        if not native_enabled():
            self.assertTrue(f["fixed_fallback"])
            self.assertEqual((f["calc_path"], f["solver_id"]), ("python", "LSODA"))
            fast = run_project(with_preset(p, "fast"))["flight"]
            self.assertEqual(xy, [fast["east_m"], fast["north_m"]])
            other = fast["assessment"]["risk"]["pairs"]["near_ground"]
            self.assertGreater(other["distance_m"], 0)
            self.assertEqual(pairs["near_ground"], other)
            return
        self.assertFalse(f["fixed_fallback"])
        self.assertEqual((f["calc_path"], f["solver_id"]), ("compiled", grid.METHOD))
        self.assertLess(math.dist(xy, run_at(baseline, 0.0, "fixed")["xy"]), 1e-6)
        self.assertAlmostEqual(
            pairs["near_ground"]["distance_m"],
            math.dist(xy, run_at(baseline, 0.3, "fixed")["xy"]),
            places=6,
        )


class HalfStep(unittest.TestCase):
    def test_reproducible_block_sample_including_partial_last_block(self):
        c = dict(seed=17, trials=203)
        ids = [i for i in range(1, 204) if grid.selected(c, i)]
        self.assertEqual([(i - 1) // 100 for i in ids], [0, 1, 2])
        other = dict(c, workers=8, sampling="sobol")
        self.assertEqual(
            ids, [i for i in reversed(range(1, 204)) if grid.selected(other, i)][::-1]
        )

    def test_strict_horizontal_boundary_and_inclusive_height_and_time(self):
        self.assertEqual(
            grid.compare(flight(), flight(0.00099, 0.001, 0.001))["status"], "ok"
        )
        self.assertEqual(grid.compare(flight(), flight(0.001))["reason"], "horizontal")
        self.assertEqual(
            grid.compare(flight(), flight(h=0.0011, t=0.0011))["reason"],
            "apogee,event_time",
        )
        mismatch = grid.compare(flight(), dict(flight(), events=[]))
        self.assertEqual(mismatch["reason"], "event_order")
        self.assertIsNone(mismatch["event_ms"])
        self.assertEqual(
            grid.compare(flight(), dict(flight(), status="truncated"))["status"],
            "warning",
        )
        self.assertEqual(
            grid.compare(flight(), flight(float("nan")))["status"], "incomplete"
        )

    def test_failure_keeps_primary_and_cancellation_propagates(self):
        a = flight()
        env = dict(gust_seed=333, wind_shear_exponent=0.26)
        old = deepcopy((a, env))
        cancel = threading.Event()
        with patch(
            "rocket.grid_check.product_flight", side_effect=ProjectError("stop")
        ) as call:
            with self.assertLogs("rocket.grid_check", level="ERROR"):
                result = grid.check_trial({}, None, env, a, cancel)
            self.assertEqual(result["status"], "incomplete")
            self.assertEqual(
                call.call_args.args[2], dict(env, fixed_mesh=True, mesh_refine=2)
            )
            self.assertIs(call.call_args.args[4], None)
            self.assertFalse(call.call_args.args[5])
            cancel.set()
            with self.assertRaises(ProjectError):
                grid.check_trial({}, None, env, a, cancel)
        self.assertEqual((a, env), old)

    def test_warning_and_incomplete_counts_never_become_a_pass(self):
        checks = grid.GridChecks()
        for index, data in enumerate(
            [
                grid.compare(flight(), flight(0.002)),
                dict(status="incomplete"),
                dict(status="fallback"),
            ],
            1,
        ):
            checks.add(
                dict(
                    index=index,
                    grid_check=data,
                    fixed_fallback=index == 3,
                    solver_id=grid.METHOD if index < 3 else "LSODA",
                )
            )
        result = checks.summary()
        self.assertEqual(result["status"], "warning")
        self.assertEqual(result["max_horizontal_mm"], 2.0)
        self.assertEqual(result["worst_index"], 1)
        self.assertEqual(result["incomplete_indices"], [2])
        self.assertEqual(result["fallback_indices"], [3])
        self.assertIn("警告", grid.message(result))
        self.assertIn("未完成比较", grid.message(result))

    def test_fallback_cannot_claim_fixed_self_check(self):
        from rocket.dispersion_report import _summary_html
        from rocket.dispersion_ui import _summary
        from rocket.error_warnings import compatibility_notice

        p = default_project()
        p["attitude"]["physics"] = "openrocket23"
        report = run_dispersion(
            p, dict(trials=1, numerical_preset="fixed", workers=1, auto_stop=False)
        )
        checks = report["summary"]["grid_check"]
        self.assertEqual(checks["status"], "unassessed")
        self.assertEqual(checks["fallback_trials"], 1)
        self.assertEqual(checks["compared"], 0)
        self.assertIsNone(checks["max_horizontal_mm"])
        notice = compatibility_notice(p)
        self.assertTrue(notice)
        self.assertIn(notice, _summary(report))
        self.assertIn(notice, _summary_html(report))

    def test_real_trial_export_and_stream_match(self):
        from rocket.dispersion_report import export_dispersion
        from rocket.dispersion_ui import _summary

        p = with_preset(default_project(), "fixed")
        p["launch"]["rail_length_m"] = 0.0
        p["wind"].update(speed_m_s=3.0, gust_enabled=True)
        c = dict(
            trials=2,
            seed=37,
            workers=1,
            auto_stop=False,
            compare_models=True,
            damping_uncertainty=True,
        )
        report = run_dispersion(p, c)
        stats = report["summary"]
        self.assertEqual(stats["near_ground"]["assessed"], 2)
        self.assertGreater(stats["near_ground"]["median_m"], 0.0)
        expected = 1 if native_enabled() else 0
        checks = stats["grid_check"]
        self.assertEqual(checks["sampled"], 1)
        self.assertEqual(checks["compared"], expected)
        if not native_enabled():
            self.assertEqual(checks["status"], "unassessed")
            self.assertEqual(checks["fallback_trials"], 2)
            self.assertEqual(len(checks["fallback_indices"]), 1)
            self.assertIsNone(checks["max_horizontal_mm"])
        stream = []
        streamed = run_dispersion(p, dict(c, workers=2), trial_sink=stream.append)
        self.assertEqual(streamed["summary"]["grid_check"], stats["grid_check"])
        self.assertEqual(stream, report["trials"])
        with tempfile.TemporaryDirectory() as folder:
            html = export_dispersion(report, folder).read_text(encoding="utf-8")
            for text in (html, _summary(report)):
                self.assertIn("固定网格 h/2 自检", text)
                self.assertIn("近地风剖面", text)
            with (Path(folder) / "trials.csv").open(encoding="utf-8-sig") as src:
                rows = list(csv.DictReader(src))
            self.assertEqual(
                sum(bool(r["grid_check_horizontal_mm"]) for r in rows), expected
            )
            self.assertTrue(all(float(r["near_ground_distance_m"]) > 0.0 for r in rows))
            self.assertIn("reference_check_status", rows[0])
            self.assertIn("LSODA 参考抽检", html)
            self.assertEqual(stats["reference_check"]["status"], "unassessed")
            self.assertEqual(
                stats["reference_check"], streamed["summary"]["reference_check"]
            )


class ReferenceCheck(unittest.TestCase):
    def test_full_blocks_independent_of_stream_and_execution_order(self):
        c = dict(seed=17, trials=1499)
        indices = [i for i in range(1, 1500) if grid.reference_selected(c, i)]
        self.assertEqual([(i - 1) // 500 for i in indices], [0, 1])
        d = dict(c, trials=1000, workers=2, sampling="sobol")
        self.assertEqual(
            indices[::-1],
            [i for i in range(1000, 0, -1) if grid.reference_selected(d, i)],
        )
        self.assertFalse(grid.reference_selected(dict(c, trials=499), indices[0]))
        checks = grid.GridChecks(reference=True)
        checks.add(dict(index=1, solver_id=grid.METHOD))
        self.assertEqual(checks.summary()["status"], "unassessed")

    def test_independent_solver_keeps_realized_inputs_and_primary(self):
        p = with_preset(default_project(), "fixed")
        env = dict(
            gust_seed=87, aero_damping="reference", fixed_mesh=True, mesh_refine=4
        )
        a = flight()
        before = deepcopy((a, p, env))
        with patch.object(
            grid, "product_flight", return_value=dict(flight(0.002), solver_id="LSODA")
        ) as solve:
            result = grid.check_trial(p, None, env, a, None, reference=True)
            q, _, e, _, models, compare = solve.call_args.args
            self.assertEqual(q["solver"]["method"], "LSODA")
            self.assertEqual(q["solver"]["rtol"], 1e-11)
            self.assertEqual(q["solver"]["atol"], 1e-12)
            self.assertEqual(q["solver"]["max_step_s"], 0.002)
            self.assertEqual(q["attitude"]["max_step_s"], 0.002)
            self.assertEqual(e, dict(gust_seed=87, aero_damping="reference"))
            self.assertFalse(compare)
            self.assertIsNone(models)
            self.assertEqual(result["reason"], "horizontal")
            self.assertEqual((a, p, env), before)
            self.assertEqual(
                grid.compare(a, a, reference=True)["reason"], "solver_changed"
            )
            solve.reset_mock()
            fallback = grid.check_trial(
                p, None, env, dict(a, fixed_fallback=True), None, reference=True
            )
            self.assertEqual(fallback["status"], "fallback")
            solve.assert_not_called()

    def test_both_audits_on_one_trial_and_cancel(self):
        from rocket.spatial import simulate_spatial
        from rocket.motor import build_motor

        p = with_preset(default_project(), "fixed")
        motor = build_motor(p)
        plain = simulate_spatial(p, motor, {})
        checked = simulate_spatial(p, motor, {}, check_grid=True, check_reference=True)
        for key in ("grid_check", "reference_check"):
            result = checked.pop(key)
            if native_enabled():
                self.assertIn("horizontal_mm", result)
            else:
                self.assertEqual(result["status"], "fallback")
        self.assertEqual(plain, checked)
        cancel = threading.Event()
        with patch.object(grid, "product_flight", side_effect=ProjectError("stop")):
            with self.assertLogs("rocket.grid_check", level="ERROR"):
                self.assertEqual(
                    grid.check_trial(p, motor, {}, flight(), cancel, reference=True)[
                        "status"
                    ],
                    "incomplete",
                )
            cancel.set()
            with self.assertRaises(ProjectError):
                grid.check_trial(p, motor, {}, flight(), cancel, reference=True)
