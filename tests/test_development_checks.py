"""The development gate must retain endpoints, event order and the original cohorts."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.benchmark_sampling import checkpoint, resume, SCHEDULE, compare
from tools.ci.paired_platforms import BASELINE, check, paired
from tools.v2_audit import ARCHIVE
from tools.v2_parity import read


class Checks(unittest.TestCase):
    def test_only_deployed_gust_compatibility_endpoints_get_a_distribution_gate(self):
        rows = read(ARCHIVE / "arm64_1000.csv")
        changed = [dict(row) for row in rows]
        changed[3]["east_m"] = str(float(rows[3]["east_m"]) + 1.0)
        self.assertAlmostEqual(paired(rows, changed)["max_m"], 1.0)
        changed[3]["order"] = "landing"
        with self.assertRaises(ValueError):
            paired(rows, changed)
        changed[3] = rows[3]
        changed[2]["east_m"] = str(float(rows[2]["east_m"]) + 0.002)
        with self.assertRaises(ValueError):
            paired(rows, changed)

    def test_platform_envelope_checks_both_statistics_and_time(self):
        base = json.loads(BASELINE.read_text())
        self.assertFalse(check(base, base))
        for key in ("p99_m", "max_m", "p99_s", "max_s"):
            changed = json.loads(BASELINE.read_text())
            name = next(iter(changed["pairs"]))
            changed["pairs"][name]["compatibility"][key] = 100.0
            self.assertEqual(check(changed, base), [(name, key, 100.0)])

    def test_resume_validates_prefix_and_full_method_pairs(self):
        rows = [
            dict(seed=seed, sampling=method, n=n, valid=n, area_m2=3.0) for seed, method, n in SCHEDULE
        ]
        with TemporaryDirectory() as folder:
            path = Path(folder) / "partial.json"
            checkpoint(path, "lsoda", rows[:3])
            self.assertEqual(resume(path, "lsoda"), rows[:3])
            with self.assertRaises(ValueError):
                resume(path, "fixed")
            checkpoint(path, "lsoda", rows[1:3])
            with self.assertRaises(ValueError):
                resume(path, "lsoda")
        self.assertTrue(compare(rows)["passed"])
        rows[0]["area_m2"] = 10.0
        self.assertFalse(compare(rows)["passed"])
        with self.assertRaises(ValueError):
            compare(rows[1:])
