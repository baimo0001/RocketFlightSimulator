"""Recompute timing medians only for complete same-input, same-physics pairs."""

from copy import deepcopy
import json
import unittest

from tools.ci.fixed_gust import PROTOCOL, ROOT
from tools.research.gust_timing import PAIR, physical_digest, summary
from tools.rules_dataset import verify_fingerprint


class GustTiming(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((ROOT / "gust_abba_128.json").read_bytes())

    def test_original_digest_only_for_default_recovery_extensions(self):
        from rocket.project import COMMAND_DEFAULTS, default_project
        from tools.rules_dataset import digest

        p = default_project()
        old = {k: p[k] for k in ("body", "attitude", "motor", "recovery", "launch", "wind")}
        old["recovery"] = {k: v for k, v in p["recovery"].items() if k not in COMMAND_DEFAULTS}
        original = digest(old)
        self.assertEqual(physical_digest(old), original)
        self.assertEqual(physical_digest(p), original)
        for section, key in (("recovery", "sample_hz"), ("recovery", "accel_errors_enabled"),
                             ("separation", "enabled"), ("recovery", "delay_s")):
            changed = deepcopy(p)
            changed[section][key] = True if key.endswith("enabled") else 50.
            self.assertNotEqual(physical_digest(changed), original)

    def test_abba_replay(self):
        self.assertEqual(self.data["protocol"], PROTOCOL)
        self.assertFalse(self.data["load_controlled"])
        self.assertEqual(self.data["summary"], summary(self.data["rows"], 128))

    def test_wrong_path_or_different_wind_invalidates_timing(self):
        for key, value in (
            ("physical_sha256", "different wind"),
            ("input_sha256", "different sample"),
            ("preset", "fast"),
            ("paths", {"compiled/LSODA": 128}),
            ("positive_gust_count", 127),
            ("auto_stop", True),
            ("completed", 127),
            ("gui_wall_through_export_s", float("inf")),
            ("gui_wall_through_export_s", 0.001),
            ("window", "different resolution"),
        ):
            rows = deepcopy(self.data["rows"])
            rows[1][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                summary(rows, 128)
        with self.assertRaises(ValueError):
            summary(self.data["rows"][:2], 128)
        with self.assertRaises(ValueError):
            summary(self.data["rows"][:2], 128, PAIR)

    def test_reverse_pair_reports_single_elapsed_times(self):
        rows = self.data["rows"][2:]
        data = summary(rows, 128, PAIR)
        self.assertEqual(data["lsoda"]["wall_s"], rows[1]["gui_wall_through_export_s"])
        self.assertEqual(data["fixed"]["wall_s"], rows[0]["gui_wall_through_export_s"])

    def test_thousand_case_pair_retains_interruption_and_all_differences(self):
        data = json.loads((ROOT / "gust_pair_1000.json").read_bytes())
        verify_fingerprint(data)
        self.assertEqual(data["protocol"], PROTOCOL)
        self.assertTrue(data["interrupted_attempt"]["restarted_full_batch"])
        self.assertFalse(data["interrupted_attempt"]["completed_batch"])
        self.assertFalse(data["load_controlled"])
        self.assertEqual(data["summary"], summary(data["rows"], 1000, PAIR))
        self.assertEqual(len(data["paired_horizontal_mm"]), 1000)
        self.assertAlmostEqual(
            data["paired_max_mm"][0], max(data["paired_horizontal_mm"]), places=12
        )
        self.assertEqual(sum(v >= 1 for v in data["paired_horizontal_mm"]), 56)

    def test_same_lsoda_run_is_not_a_second_independent_timing(self):
        first = json.loads((ROOT / "gust_pair_1000.json").read_bytes())
        replay = json.loads((ROOT / "gust_repeat_1000.json").read_bytes())
        verify_fingerprint(replay)
        self.assertEqual(replay["previous_pair_sha256"], first["sha256"])
        self.assertTrue(replay["shared_lsoda"])
        self.assertEqual(replay["rows"][0], first["rows"][1])
        self.assertEqual(replay["maximum_repeat_shift_mm"], 0.0)
        self.assertEqual(replay["paired_max_mm"], first["paired_max_mm"][0])
        self.assertEqual(
            replay["summary"], summary(replay["rows"], 1000, ("lsoda", "fixed"))
        )
