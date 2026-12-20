"""Keep the two cap experiments, patched replays and original gates distinct."""

import gzip
import json
import tempfile
from pathlib import Path
import unittest

from tools.research import or_controls as controls


def read(name):
    return controls.review(name, controls.DATA / (name + ".json.gz"))


class OpenRocketControls(unittest.TestCase):
    def test_shared_cap_changes_entry_while_landing_cap_does_not_move_it_materially(
        self,
    ):
        shared, landing = read("caps"), read("landing")
        self.assertEqual(tuple(shared), controls.CAPS)
        self.assertEqual(tuple(landing), controls.LANDING_CAPS)
        self.assertGreater(shared["0.0025"]["entry_m"], 1.0)
        for row in landing.values():
            self.assertEqual(row["count"], 120)
            self.assertEqual(row["changed_event"], 0)
            self.assertLess(row["entry_time_s"], 1e-11)
            self.assertLess(row["entry_m"], 1e-10)
            self.assertEqual(row["tumble"]["count"], 8)
            self.assertAlmostEqual(row["entry_residual"]["p95_s"], 0.13515409)
        self.assertEqual(landing["0.5"]["full"]["outside"], 54)
        tightest = landing["0.001"]
        self.assertEqual(tightest["new"]["outside"], 0)
        self.assertEqual(tightest["full"]["outside"], 36)
        self.assertEqual(tightest["without_tumble"]["full"]["outside"], 31)
        self.assertLess(tightest["without_tumble"]["entry_lag"]["max_s"], 0.001)
        self.assertEqual(tightest["without_tumble"]["remaining"]["outside"], 30)
        self.assertEqual(
            sum(
                tightest[k]["entry_residual"]["outside"]
                for k in ("tumble", "without_tumble")
            ),
            tightest["entry_residual"]["outside"],
        )
        self.assertLess(tightest["or_change_from_previous"]["max_s"], 0.001)
        self.assertEqual(controls.times([-0.05, 0.05, 0.049])["outside"], 2)

    def test_same_and_fresh_jvm_repeats_keep_deployment_but_can_move_endpoints(self):
        cases = read("jvm")
        self.assertEqual(set(cases), set(controls.IDS))
        for key, cells in cases.items():
            self.assertEqual(len(cells), 4)
            for cell in cells.values():
                self.assertEqual(cell["deployment"], 1)
                self.assertEqual(cell["xy"] > 1, key == "prospective_40_matched")

    def test_mislabeled_runs_and_changes_to_recorded_inputs_are_detected(self):
        path = controls.DATA / "jvm.json.gz"
        raw = json.loads(gzip.decompress(path.read_bytes()))
        cells = raw["data"]["cases"][controls.IDS[0]]
        cells["normal_same"][0]["class_loads"] = ["compiled"]
        with self.assertRaisesRegex(ValueError, "class checks"):
            controls.jvm_summary(raw["data"])
        with tempfile.TemporaryDirectory() as folder:
            altered = Path(folder) / "altered.gz"
            altered.write_bytes(gzip.compress(json.dumps(raw).encode()))
            with self.assertRaisesRegex(ValueError, "archive or protocol"):
                controls.review("jvm", altered)
        with self.assertRaisesRegex(ValueError, "archive or protocol"):
            controls.review("caps", path)
