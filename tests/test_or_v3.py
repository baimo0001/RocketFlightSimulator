"""Verify the two registered comparisons offline, including the failed gates."""

import json
from pathlib import Path
import unittest

from tools.research import or_v3_review as review
from tools.research.review_platforms import matches


class Comparator(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = review.review()

    def test_registered_cohort_and_frozen_verdict(self):
        saved = json.loads((review.DATA / "summary.json").read_bytes())
        actual = json.loads(json.dumps(self.report, allow_nan=False))
        self.assertTrue(matches(actual, saved))
        for name in ("product", "isolated"):
            result = self.report[name]
            for metric, limit in review.LIMITS.items():
                self.assertEqual(
                    result["observed"][metric] <= limit, result["passed"][metric]
                )
            self.assertEqual(len(result["rows"]), 120)
            self.assertEqual(len(result["coefficients"]), 8)
            self.assertEqual({v["n"] for v in result["coefficients"].values()}, {4320})
        self.assertEqual(len(self.report["product"]["outside"]), 36)
        self.assertFalse(self.report["isolated"]["passed"]["full_p95_s"])
        old = set(self.report["product"]["outside"])
        new = set(self.report["isolated"]["outside"])
        self.assertEqual(len(new), 7)
        self.assertEqual(new - old, {"prospective_25_geometry"})
        self.assertIn("prospective_54_geometry", old - new)
        self.assertTrue({"prospective_35_geometry", "prospective_35_matched"} <= new)
        self.assertEqual(
            sum(
                r["tumble"] and r["id"] in new for r in self.report["isolated"]["rows"]
            ),
            5,
        )

    def test_offline_input_lock_rejects_modified_property_hash(self):
        protocol, _, entries, _ = review.ex.inputs()
        rows = review.load(review.DATA, "seeds", protocol, entries)["seeds"]
        rows[0]["properties_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "Changed property"):
            review.verify_design(entries, "seeds", rows)

    def test_distinct_clocks_and_seed_controls(self):
        spread = self.report["seeds"]
        self.assertEqual(len(spread), 8)
        self.assertLess(max(r["apogee_m"] for r in spread.values()), 0.002)
        self.assertGreater(spread["35_matched"]["landing_m"], 1)
        for step in review.STEPS:
            d = self.report["clocks"][step]
            self.assertEqual((d["tumble"]["n"], d["tumble"]["maximum"]), (8, 0))
            self.assertTrue(0 < d["other"]["maximum"] < 0.001)

    def test_new_grid_audits_share_the_original_primary_results(self):
        def read(name):
            return json.loads(Path(name).read_bytes())

        grid = read(review.DATA / "grid.json")
        old = read(review.old.DATA / "grid.json")
        self.assertEqual({k: grid[k] for k in old}, old)
        self.assertEqual(grid["reference_summary"]["compared"], 2)
        for name in ("cpu.json", "cpu_repeat.json"):
            cpu = read(review.DATA / name)
            self.assertEqual(cpu["primary_sha256"], old["primary_sha256"])
            self.assertEqual(set(cpu["reference_ns"]), set(grid["reference_checks"]))
            self.assertEqual(set(cpu["check_ns"]), set(old["checks"]))
            extra = sum(cpu["reference_ns"].values()) + sum(cpu["check_ns"].values())
            self.assertAlmostEqual(
                cpu["relative_to_remaining_pct"],
                100 * extra / (cpu["total_ns"] - extra),
            )
