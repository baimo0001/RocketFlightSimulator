import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from jsonschema import Draft202012Validator
from rocket.flight_card import check_card, SCHEMA
from rocket.project import ProjectError


class CardTests(unittest.TestCase):
    def test_examples(self):
        Draft202012Validator.check_schema(json.loads(SCHEMA.read_text(encoding="utf-8")))
        for tier in ("T0", "T1", "T2"):
            self.assertEqual(check_card(Path(f"examples/flight_cards/{tier}.json"))["tier"], tier)

    def test_invalid_and_private_fields(self):
        card = json.loads(Path("examples/flight_cards/T0.json").read_text())
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "card.json"
            for change in [
                dict(tier="T1"),
                dict(tier="T2"),
                dict(latitude=5),
                dict(motor=""),
                dict(apogee_m=True),
                dict(launch_mass_kg=float("inf")),
                dict(samples=[dict(time_s=t, altitude_agl_m=0.0) for t in (1.0, 1.0)]),
            ]:
                path.write_text(json.dumps(dict(card, **change)))
                with self.assertRaises(ProjectError):
                    check_card(path)
            path.write_text('{"tier":"T1","tier":"T0"}')
            result = subprocess.run(
                [sys.executable, "app.py", "--check-card", str(path)], capture_output=True
            )
            self.assertEqual(result.returncode, 1)
            self.assertNotIn(b"Traceback", result.stderr)
