"""Offline replay of the production checks, independent of Java and local timing."""

import json
import math
import unittest

from rocket.grid_check import GridChecks, METHOD, selected
from tools.research import friction_review, gust_external, wind_ramp
from tools.research.review21 import DATA, read

ROOT = DATA.parent / "controls"
BUILD = "b3ffe3011adcc278591de52b00de3a2ab199db5b"


class ControlsArchive(unittest.TestCase):
    def test_native_and_local_results_preserve_every_previous_row(self):
        native = ROOT / "native"
        self.assertEqual(friction_review.native(native, 50635222878, BUILD), 50635222878)
        jobs = json.loads((native / "manifest.json").read_bytes())["jobs"]
        self.assertEqual(sum(j.get("product_checks") == "success" for j in jobs), 3)
        guard = friction_review.analyze(read(ROOT / "guard.json.gz"))
        self.assertEqual(guard["total"], 432)
        self.assertEqual(guard["changed"], [])
        rerun, report = gust_external.load(ROOT / "external")
        self.assertEqual(report["source_commit"], BUILD)
        self.assertTrue(report["clean_rocket_tree"])
        self.assertEqual(rerun["local"], gust_external.load(gust_external.DATA)[0]["local"])

    def test_short_rail_subset_matches_original_wind_measurements(self):
        expected = {}
        for row in read(DATA / "wind.json.gz")[:420]:
            if row["wind"] == "power" and row["rail"] < 0.5:
                for name in ("fast", "fixed"):
                    ends = [wind_ramp.run_at(row, h, name)["xy"] for h in (0.0, 0.3)]
                    expected[row["index"], name] = math.dist(*ends)
        results = json.loads((ROOT / "wind.json").read_bytes())
        self.assertEqual(len(results), len(expected))
        for row in results:
            self.assertTrue(row["primary_unchanged"])
            self.assertAlmostEqual(
                row["measured_m"], expected.pop((row["index"], row["solver"])), places=12
            )
            self.assertEqual(row["measured_m"], row["expected_m"])
        self.assertEqual(expected, {})

    def test_same_endpoints_and_recomputed_half_step_summary(self):
        grid = json.loads((ROOT / "grid.json").read_bytes())
        cpu = json.loads((ROOT / "cpu.json").read_bytes())
        ref = next(r for r in read(DATA / "cpu.json.gz") if r["engine"] == "fixed")
        self.assertEqual(grid["primary_sha256"], ref["points_sha256"])
        self.assertEqual(grid["inputs_sha256"], ref["input_sha256"])
        self.assertEqual(grid["paths"], ref["paths"])
        self.assertEqual(cpu["primary_sha256"], grid["primary_sha256"])
        self.assertEqual(set(cpu["check_ns"]), set(grid["checks"]))
        ns = sum(cpu["check_ns"].values())
        self.assertAlmostEqual(100 * ns / (cpu["total_ns"] - ns), cpu["relative_to_remaining_pct"])
        checks = GridChecks()
        for i in range(1, 1001):
            row = dict(index=i, solver_id=METHOD)
            check = grid["checks"].get(str(i))
            self.assertEqual(check is not None, selected(dict(trials=1000, seed=20261207), i))
            if check:
                row.update(grid_check=check)
            checks.add(row)
        self.assertEqual(checks.summary(), grid["summary"])
