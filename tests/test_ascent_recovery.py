"""The command, physical deployment, and apex are separate events."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from rocket.accelerator import Point
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.project import (
    ProjectError,
    default_project,
    load_project,
    save_project,
    validate_project,
)
from rocket.report import EVENT_LABELS


class AscentRecovery(unittest.TestCase):
    def setUp(self):
        self.p = default_project()
        self.motor = build_motor(self.p)
        self.r = self.p["recovery"]
        self.r.update(
            mode="ascent_altitude",
            deploy_altitude_m=90.0,
            delay_s=0.1,
            fallback_s=0.0,
            inflation_time_s=0.1,
            area_m2=0.02,
        )

    def fly(self, **env):
        flight = integrate_flight(
            self.p, self.motor, dict(skip_risk=True, **env), retain_samples=False
        )
        self.assertEqual(flight["status"], "landed")
        events = {e["event"]: e for e in flight["events"]}
        self.assertEqual(len(events), len(flight["events"]))
        self.assertFalse(set(events).difference(EVENT_LABELS))
        return flight, events

    def test_rising_crossing_and_inflation_are_independent_of_output_grid(self):
        self.p["solver"]["output_step_s"] = 1.0
        methods = ["LSODA", "DOP853"]
        if Point and os.environ.get("NEBULA_PURE_PYTHON") != "1":
            methods.append("fixed-DOP853")
        peaks = []
        for method in methods:
            with self.subTest(method=method):
                self.p["solver"]["method"] = method
                flight, events = self.fly(fixed_mesh=method == "fixed-DOP853")
                self.assertEqual(flight["solver_id"], method)
                command, opened = (
                    events["recovery_trigger_command"],
                    events["deployment"],
                )
                self.assertEqual(
                    flight["summary"]["recovery_trigger_reason"], "ascent_altitude"
                )
                self.assertAlmostEqual(command["altitude_m"], 90.0, places=7)
                self.assertGreater(command["velocity_m_s"], 0)
                self.assertAlmostEqual(
                    opened["time_s"] - command["time_s"], 0.1, places=9
                )
                self.assertGreater(opened["altitude_m"], command["altitude_m"])
                phases = {row["phase"]: row["time_s"] for row in flight["phases"]}
                self.assertAlmostEqual(
                    phases["recovery_ascent"] - opened["time_s"], 0.1
                )
                self.assertAlmostEqual(phases["descent"], events["apogee"]["time_s"])
                peaks.append(events["apogee"]["altitude_m"])
        self.assertLess(max(peaks) - min(peaks), 0.001)

    def test_sensor_bias_and_delay_affect_different_events(self):
        self.r.update(sensor_bias_m=0.4, fallback_s=2.0)
        flight, events = self.fly(sensor_bias_m=0.6, deployment_delay_offset_s=0.3)
        command = events["recovery_trigger_command"]
        self.assertAlmostEqual(command["altitude_m"], 89.0)
        self.assertAlmostEqual(flight["summary"]["recovery_trigger_altitude_m"], 89.0)
        self.assertAlmostEqual(events["deployment"]["time_s"] - command["time_s"], 0.4)
        self.assertLess(command["time_s"], 2.0)
        self.assertGreater(events["deployment"]["time_s"], 2.0)

    def test_two_height_crossings_inside_one_step_still_latch_the_rising_one(self):
        def to_apex(height):
            self.r["deploy_altitude_m"] = height
            return integrate_flight(
                self.p, self.motor, retain_samples=False, ascent_only=True
            )

        for method in ("LSODA", "fixed-DOP853"):
            with self.subTest(method=method):
                self.p["solver"]["method"] = method
                peak = to_apex(1000.0)["summary"]["apogee_m"]
                below, above = to_apex(peak - 1.0e-6), to_apex(peak + 1.0e-6)
                self.assertIsNone(above["summary"]["recovery_trigger_time_s"])
                command = next(
                    e
                    for e in below["events"]
                    if e["event"] == "recovery_trigger_command"
                )
                self.assertGreater(command["velocity_m_s"], 0)
                self.assertLess(command["time_s"], below["summary"]["apogee_time_s"])
                self.assertAlmostEqual(command["altitude_m"], peak - 1.0e-6, places=8)
                self.assertIsNone(below["summary"]["deployment_time_s"])

    def test_preburnout_threshold_and_expired_timer_wait_for_unlock(self):
        for mode in ("ascent_altitude", "liftoff_timer"):
            with self.subTest(mode=mode):
                self.r.update(mode=mode, timer_s=0.1, deploy_altitude_m=5.0)
                _, events = self.fly()
                self.assertEqual(
                    events["recovery_trigger_command"]["time_s"],
                    self.motor.burnout_time,
                )
                self.assertAlmostEqual(
                    events["deployment"]["time_s"], self.motor.burnout_time + 0.1
                )
        self.p["launch"]["rail_length_m"] = 80.0  # synthetic late guide release
        _, events = self.fly()
        self.assertGreater(events["rail_exit"]["time_s"], self.motor.burnout_time)
        self.assertEqual(
            events["recovery_trigger_command"]["time_s"], events["rail_exit"]["time_s"]
        )

    def test_timer_starts_at_liftoff_and_can_back_up_an_unreachable_threshold(self):
        self.r.update(deploy_altitude_m=1000.0, fallback_s=8.0, timer_s=2.0)
        for mode, reason, seconds in (
            ("ascent_altitude", "fallback_timer", 8.0),
            ("liftoff_timer", "liftoff_timer", 2.0),
        ):
            with self.subTest(mode=mode):
                self.r["mode"] = mode
                flight, events = self.fly()
                deadline = events["liftoff"]["time_s"] + seconds
                self.assertAlmostEqual(
                    events["recovery_trigger_command"]["time_s"], deadline
                )
                self.assertAlmostEqual(
                    events["deployment"]["time_s"], deadline + self.r["delay_s"]
                )
                self.assertEqual(flight["summary"]["recovery_trigger_reason"], reason)
                self.assertAlmostEqual(
                    flight["summary"]["recovery_trigger_time_s"], deadline
                )

    def test_disabled_backup_and_late_timer_leave_chute_stowed(self):
        self.r.update(deploy_altitude_m=1000.0)
        flight, events = self.fly()
        self.assertNotIn("deployment", events)
        self.assertIsNone(flight["summary"]["recovery_trigger_reason"])
        self.assertEqual(flight["summary"]["late_deployments"], [])
        self.r.update(mode="liftoff_timer", timer_s=100.0)
        late, events = self.fly()
        self.assertNotIn("recovery_trigger_command", events)
        self.assertEqual(late["summary"]["late_deployments"], ["primary"])
        self.r.update(timer_s=2.0, delay_s=100.0)
        late, events = self.fly()
        self.assertIn("recovery_trigger_command", events)
        self.assertNotIn("deployment", events)
        self.assertEqual(late["summary"]["late_deployments"], ["primary"])
        self.assertNotIn("落地前未满足开伞条件。", late["warnings"])

    def test_timer_boundary_at_truncation_does_not_extrapolate(self):
        self.r.update(mode="liftoff_timer", timer_s=2.0)
        _, events = self.fly()
        for name in ("recovery_trigger_command", "deployment"):
            with self.subTest(event=name):
                self.p["solver"]["max_time_s"] = events[name]["time_s"]
                short = integrate_flight(self.p, self.motor)
                self.assertEqual(short["status"], "truncated")
                self.assertEqual(short["events"][-1]["event"], name)
                self.assertEqual(short["samples"][-1]["time_s"], events[name]["time_s"])

    def test_descent_main_and_old_primary_keep_their_direction(self):
        self.r["main"].update(enabled=True, mode="altitude", deploy_altitude_m=30.0)
        _, events = self.fly()
        self.assertAlmostEqual(events["main_deployment"]["altitude_m"], 30.0)
        self.assertLess(events["main_deployment"]["velocity_m_s"], 0.0)
        self.r.update(mode="altitude", delay_s=0.0, sensor_bias_m=5.0, fallback_s=2.0)
        flight, events = self.fly()
        self.assertNotIn("recovery_trigger_time_s", flight["summary"])
        self.assertNotIn("recovery_trigger_command", events)
        self.assertAlmostEqual(events["deployment"]["altitude_m"], 90.0)
        self.assertLess(events["deployment"]["velocity_m_s"], 0.0)

    def test_primary_during_ascent_and_apogee_main_across_attitude_modes(self):
        self.p["wind"].update(speed_m_s=3.0, direction_deg=32.0)
        self.p["launch"].update(rail_tilt_deg=2.1, rail_azimuth_deg=26.0)
        self.r["main"].update(enabled=True, mode="apogee", delay_s=0.14)
        for physics, mode in (
            ("standard", "A"),
            ("standard", "B"),
            ("standard", "fixed"),
            ("openrocket23", "B"),
        ):
            with self.subTest(physics=physics, mode=mode):
                self.p["attitude"].update(physics=physics, mode=mode)
                _, events = self.fly()
                peak = events["apogee"]["time_s"]
                self.assertLess(events["deployment"]["time_s"], peak)
                reference = events.get("recovery_trigger", events["apogee"])["time_s"]
                self.assertGreaterEqual(reference, peak)
                self.assertAlmostEqual(
                    events["main_deployment"]["time_s"], reference + 0.14
                )

    def test_legacy_model_rejects_new_control_law(self):
        self.p["attitude"]["physics"] = "legacy16"
        with self.assertRaisesRegex(ProjectError, "1.6"):
            integrate_flight(self.p, self.motor)

    def test_project_round_trip_and_pre_trigger_file_migration(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "recovery.json"
            self.r.update(sensor_bias_m=-0.6, fallback_s=2.7, timer_s=3.2)
            for mode in ("ascent_altitude", "liftoff_timer"):
                self.r["mode"] = mode
                save_project(self.p, path)
                self.assertEqual(load_project(path), self.p)
            old = default_project()
            old.pop("separation")
            for key in ("sensor_bias_m", "timer_s", "fallback_s"):
                old["recovery"].pop(key)
            path.write_text(json.dumps(old), encoding="utf-8")
            self.assertEqual(load_project(path), default_project())

    def test_project_rejects_invalid_times_and_nonfinite_bias(self):
        for key, value in (
            ("timer_s", -0.1),
            ("fallback_s", -1.0),
            ("sensor_bias_m", float("nan")),
        ):
            with self.subTest(key=key), self.assertRaises(ProjectError):
                validate_project(dict(self.p, recovery={**self.r, key: value}))
