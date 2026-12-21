"""Fail closed on a changed cohort, new outlier, regression or missed audit."""

from copy import deepcopy
from itertools import combinations
import json
from pathlib import Path
import unittest

from tools.ci import compatibility as compat
from tools.ci.v3_qualification import compare, verify_grid


class Qualification(unittest.TestCase):
    def test_timing_fails_even_when_totals_are_unchanged(self):
        rows = {i: (0.01, 0.01) for i in range(120)}
        rows.update({0: (0.051, 0.06), 1: (0.07, 0.08)})
        same = compare(rows, rows)
        self.assertFalse(same["duration"]["original_pass"])
        self.assertTrue(same["replay"]["original_pass"])
        self.assertTrue(same["duration"]["no_regression"])
        swap = compare(rows, {**rows, 0: rows[2], 2: rows[0]})
        self.assertEqual(swap["duration"]["added"], [2])
        self.assertFalse(swap["replay"]["no_regression"])
        worse = compare(rows, {**rows, 0: (0.052, 0.061)})
        self.assertEqual(worse["duration"]["worse"], [0])
        self.assertFalse(worse["replay"]["no_regression"])
        with self.assertRaises(ValueError):
            compare(rows, {**rows, 120: (0, 0)})

    def test_strict_grid_threshold_and_incomplete_reference(self):
        original = json.loads(Path("validation/development/v3/grid.json").read_bytes())
        verify_grid(original)
        for key in ("checks", "reference_checks"):
            original[key] = {int(k): v for k, v in original[key].items()}
        verify_grid(original)
        for field, value in (
            ("max_horizontal_mm", 1),
            ("compared", 1),
            ("fallback_trials", 1),
        ):
            data = deepcopy(original)
            data["reference_summary"][field] = value
            with self.assertRaises(ValueError):
                verify_grid(data)

    def test_each_pair_and_each_cohort_is_required(self):
        def batch(n):
            return dict(
                horizontal_m=dict(n=n, maximum=0.001),
                time_s=dict(n=n, maximum=0.001),
                within_candidate=True,
            )

        data = dict(
            pairs={
                a + "/" + b: dict(all_600=batch(600), new_510=batch(510))
                for a, b in combinations(compat.PLATFORMS, 2)
            }
        )
        self.assertEqual(compat.release_failures(data), [])
        first = next(iter(data["pairs"].values()))
        first["all_600"]["time_s"]["maximum"] = 0.00101
        first["new_510"]["horizontal_m"]["maximum"] = 0.002
        first["new_510"]["within_candidate"] = False
        self.assertEqual(len(compat.release_failures(data)), 3)
