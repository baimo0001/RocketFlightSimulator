import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.research import flight_seal as seal
from tools.research.flight_registry import inspect_roster, write_manifest


class SealTest(unittest.TestCase):
    def setUp(self):
        private = TemporaryDirectory()
        self.addCleanup(private.cleanup)
        self.root = Path(private.name)
        (self.root / "raw").mkdir()
        for name in ("registration.csv", "bench.csv", "inputs.csv"):
            (self.root / name).write_bytes((seal.TEMPLATES / name).read_bytes())

    def populated(self):
        def add(name, **data):
            path = self.root / (name + ".csv")
            headers = path.read_text(encoding="utf-8-sig").splitlines()[0].split(",")
            with path.open("a", newline="") as out:
                csv.DictWriter(out, fieldnames=headers, restval="1").writerow(data)

        def attachment(value):
            key = seal.sha(value.encode())
            (self.root / "raw" / key).write_text(value)
            return key

        for g in range(15):
            key = attachment(f"synthetic bench {g}")
            add("bench", lot_id=str(g), bench_sha256=key)
            for i in range(4):
                k = f"{g}-{i}"
                add(
                    "registration",
                    record_id=k,
                    configuration_id=str(g),
                    airframe_id=str(g),
                    lot_id=str(g),
                    bench_sha256=key,
                )
                add(
                    "inputs",
                    record_id=k,
                    wind_sha256=attachment("wind"),
                    project_sha256=attachment("project"),
                )
        _, rows = inspect_roster((self.root / "registration.csv").read_bytes())
        write_manifest(self.root / "manifest.json", rows)
        for name in ("factors", "predicted", "unscaled"):
            values = {
                r["record_id"]: 1.1
                for r in rows
                if (name == "factors") == (r["role"] == "calibration")
            }
            (self.root / (name + ".json")).write_text(json.dumps(values))

    def test_stage_integrity_external_receipts_and_no_observations_needed(self):
        with self.assertRaises(ValueError):
            seal.seal(self.root, "inputs")
        self.populated()
        first = seal.seal(self.root, "inputs")
        with self.assertRaises(FileExistsError):
            seal.seal(self.root, "inputs")
        with self.assertRaises(ValueError):
            seal.seal(self.root, "predictions", "0" * 64)
        second = seal.seal(self.root, "predictions", first)
        doc = seal.verify(self.root, "predictions", second)
        self.assertEqual(doc["record"]["drag_scale"], 1.1)
        (self.root / "raw" / seal.sha(b"wind")).write_text("changed")
        with self.assertRaises(ValueError):
            seal.verify(self.root, "predictions", second)

    def test_no_role_or_column_leaks(self):
        self.populated()
        first = seal.seal(self.root, "inputs")
        (self.root / "predicted.json").write_bytes(
            (self.root / "factors.json").read_bytes()
        )
        with self.assertRaises(ValueError):
            seal.seal(self.root, "predictions", first)
        self.assertFalse((self.root / "predictions.lock.json").exists())
        path = self.root / "inputs.csv"
        path.write_text(path.read_text().replace("source,", "observed,"))
        with self.assertRaises(ValueError):
            seal.reported(self.root)
