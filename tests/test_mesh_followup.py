"""Regression checks for the experimental grid. Production eligibility remains unchanged."""

from copy import deepcopy
import gzip
import json
import math
from pathlib import Path
import unittest

import numpy as np

from rocket.accelerator import Point
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.project import ProjectError
from tools.research import mesh_followup as study

DATA = Path("validation/development/mesh_followup")


class MeshFollowup(unittest.TestCase):
    def test_low_mach_gate_and_preserved_nodes(self):
        t = np.array([0.0, 0.02, 0.04, 0.05, 0.06])
        a = math.pi / 4
        info = [
            dict(alpha=v, mach=m)
            for v, m in [
                (a, 0.04),
                (a + 0.01, 0.04),
                (a, 0.05),
                (a + 0.01, 0.05),
                (a, 0.06),
            ]
        ]
        starts = study.crossing_cells(t, info)
        np.testing.assert_array_equal(starts, t[:2])
        refined = study.subdivide(t, starts)
        self.assertTrue(np.all(np.diff(refined) > 0))
        np.testing.assert_array_equal(refined[[0, 256, 512, 513, 514]], t)
        self.assertIs(study.subdivide(t, np.array([])), t)

    def test_original_thresholds_include_all_events_and_flags(self):
        a = dict(
            status="landed",
            events=["apogee", "deployment", "landing"],
            times_s=[0.0, 1.0, 2.0],
            xy=[0.0, 0.0],
            metrics={"apogee_m": 0.0},
            flags={},
            decisions={},
        )
        self.assertTrue(study.difference(a, a)["passed"])
        for change in [
            dict(xy=[0.0008, 0.0008]),
            dict(xy=[0.001, 0.0]),
            dict(metrics={"apogee_m": 0.0011}),
            dict(times_s=[0.0, 1.0011, 2.0]),
            dict(flags={"launch": ["flag"]}),
            dict(decisions={"stable": False}),
        ]:
            self.assertFalse(study.difference(a, a | change)["passed"])
        for change in (
            dict(events=list(reversed(a["events"]))),
            dict(status="truncated"),
            dict(xy=[math.nan, 0.0]),
        ):
            with self.assertRaises(ValueError):
                study.difference(a, a | change)

    def test_no_missing_cases_or_backend_substitutions(self):
        rows = json.loads(
            gzip.decompress((DATA / "uniform_local.json.gz").read_bytes())
        )["rows"]
        first = study.analyze(rows)["candidate"]
        self.assertEqual(first["additional_60"]["failures"], [180, 202])
        for bad in (rows[:-1], rows[:1] + rows[:-1]):
            with self.assertRaises(ValueError):
                study.analyze(bad)
        for field, value in [
            ("calc_path", "python"),
            ("solver_id", "LSODA"),
            ("boundary", True),
            ("max_steps_s", {"boost": 0.000126}),
        ]:
            bad = deepcopy(rows[0])
            bad["candidate"][field] = value
            with self.assertRaises(ValueError):
                study.analyze([bad, *rows[1:]])

    @unittest.skipUnless(Point, "compiled extension required")
    def test_live_crossing_retains_compatibility_and_product_guard(self):
        project = study.project(180)
        motor = build_motor(project)
        with self.assertRaises(ProjectError):
            integrate_flight(project, motor, {"fixed_mesh": True})
        row = study.measure(180, boundary=True)
        self.assertTrue(row["candidate"]["crossing_starts_s"])
        self.assertGreater(row["candidate"]["provisional_nfev"], 0)
        self.assertTrue(study.difference(row["reference"], row["candidate"])["passed"])
        self.assertEqual(row["candidate"]["solver_id"], "fixed-DOP853+descent23")
