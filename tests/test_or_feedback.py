"""Check the original 60 JVM entries and the distinct, instrumented Java repeats."""

import gzip
import json
import unittest

from tools.research import deployment_spread as replay
from tools.research import or_feedback as feedback


class Feedback(unittest.TestCase):
    def test_all_original_groups_and_recomputed_distances(self):
        original = json.loads(
            gzip.decompress((feedback.DATA / "jvm.json.gz").read_bytes())
        )
        measured = json.loads((feedback.DATA / "spread.json").read_bytes())
        self.assertEqual(measured["source"], original["sha256"])
        self.assertEqual(set(measured["cases"]), set(feedback.IDS))
        for key, cases in measured["cases"].items():
            self.assertEqual(set(cases), set(original["data"]["cases"][key]))
            for case in cases.values():
                rows = case["endpoints"]
                self.assertEqual(len(rows), 5)
                self.assertEqual(rows[0]["old"], rows[0]["fixed_times"])
                for method in ("old", "fixed_times", "new"):
                    distance = replay.diameter([r[method][:2] for r in rows])
                    self.assertAlmostEqual(
                        distance, case["horizontal_m"][method], places=13
                    )
                    if method != "old":
                        self.assertLess(distance, 1e-11)
                if key == "prospective_40_matched":
                    self.assertGreater(case["horizontal_m"]["old"], 0.9)

    def test_held_steps_match_first_run_and_change_only_candidate_selection(self):
        data = feedback.load(feedback.DATA / "feedback.json.gz")
        summary = feedback.analyze(data)
        for key, modes in summary.items():
            self.assertEqual(set(modes), {"normal", "xint"})
            for row in modes.values():
                self.assertLess(row["held"]["entry_m"], 1e-10)
                self.assertLess(row["free"]["entry_m"], 1e-10)
                self.assertLess(row["held"]["landing_m"], 1e-6)
                if key == "prospective_40_matched":
                    self.assertIsNotNone(row["over_ms"])
                    self.assertGreater(row["replaced"], 0)
        batch = data["groups"]["prospective_40_matched"]["normal"]
        batch["steps"][1][1][2] += 1e-6
        with self.assertRaisesRegex(ValueError, "Wrong step"):
            feedback.compare(batch)
