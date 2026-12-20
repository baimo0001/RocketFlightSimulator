from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.research.flight_registry import inspect_roster, write_manifest
from tools.research.flight_score import score

HEADER = Path("examples/flight_registry/registration.csv").read_bytes()


def roster():
    return [
        f"flight{n},config{n // 4},body{n // 4},lot{n // 4},{n // 4:064x}\n".encode()
        for n in range(60)
    ]


class Roster(unittest.TestCase):
    def test_empty_partial_and_complete_groups(self):
        empty, rows = inspect_roster(HEADER)
        self.assertIsNone(rows)
        self.assertEqual(empty["missing"], 60)
        partial, rows = inspect_roster(HEADER + b"".join(roster()[:5]))
        self.assertIsNone(rows)
        self.assertEqual(partial["groups"], 2)
        report, rows = inspect_roster(HEADER + b"".join(roster()))
        self.assertTrue(report["complete"])
        heights = {r["record_id"]: 100.0 for r in rows if r["role"] == "validation"}
        self.assertEqual(len(heights), 40)
        self.assertEqual(score(rows, heights, heights)["n"], 40)
        with TemporaryDirectory() as folder:
            dest = Path(folder) / "locked.json"
            with self.assertRaises(ValueError):
                write_manifest(dest, None)
            self.assertFalse(dest.exists())
            write_manifest(dest, rows)
            with self.assertRaises(FileExistsError):
                write_manifest(dest, rows)

    def test_group_leaks_and_outcome_fields_rejected(self):
        data = roster()
        with self.assertRaises(ValueError):
            inspect_roster(HEADER.rstrip() + b",apogee_m\n")
        for old, new in [
            (b"flight4", b"flight0"),
            (b"lot1", b"lot0"),
            (b"body1", b"body0"),
            (b"0" * 63 + b"1", b"0" * 64),
            (b"0" * 63 + b"1", b"unknown"),
        ]:
            invalid = HEADER + b"".join(data[:4]) + data[4].replace(old, new)
            with self.assertRaises(ValueError):
                inspect_roster(invalid)
