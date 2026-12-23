from copy import deepcopy
from datetime import date, timedelta
import json
import unittest
from unittest.mock import patch

import pytest

from tools.ci import nightly_grid as ng
from tools.ci.release_nights import verify
from tools.rules_dataset import digest


def night(n, **overrides):
    day = ng.EPOCH + timedelta(days=n)
    data = dict(
        day=day.isoformat(),
        source="test",
        event="schedule",
        attempt=1,
        first=ng.indices(day.isoformat()).start,
        run=str(100 + n),
        geometries=[f"{n}-{i}" for i in range(ng.SIZE)],
        clean=True,
        comparisons={name: dict(n=ng.SIZE, failures=[]) for name in ng.PAIRS},
        candidates={name: name for name in ng.fg.PLATFORMS},
    )
    data.update(overrides)
    return dict(data, sha256=digest(data))


def test_stable_release_recounts_the_frozen_series(tmp_path):
    release = date(2027, 1, 7)
    runs, reports = [], []
    for i in range(2, 17):  # UTC 2026-12-23 (RC1) through 2027-01-06.
        item = night(i, source="rc" if i == 2 else "test", commit=f"commit-{i}")
        reports.append(item)
        runs.append(
            dict(
                id=int(item["run"]),
                run_number=i,
                head_branch="main",
                event="schedule",
                run_attempt=1,
                status="completed",
                conclusion="success",
                head_sha=item["commit"],
                created_at=item["day"] + "T02:00:00Z",
                updated_at=item["day"] + "T04:00:00Z",
            )
        )
        dest = tmp_path / item["run"]
        dest.mkdir()
        (dest / "night.json").write_text(json.dumps(item))
    history = tmp_path / "runs.json"
    history.write_text(json.dumps(runs))
    counts = dest / "streak.json"
    counts.write_text(json.dumps(ng.streak(reports, item["day"], "test")))
    assert verify(tmp_path, release, "test")["clean_nights"] == 14
    for day, source in [
        (release, "rc"),
        (release - timedelta(days=1), "test"),
        (release + timedelta(days=1), "test"),
    ]:
        with pytest.raises(ValueError):
            verify(tmp_path, day, source)
    for bad in (
        dict(run_attempt=2),
        dict(conclusion="failure"),
        dict(event="push"),
        dict(head_branch="other"),
        dict(head_sha="unrelated"),
    ):
        history.write_text(json.dumps([*runs[:-1], dict(runs[-1], **bad)]))
        with pytest.raises(ValueError):
            verify(tmp_path, release, "test")
    history.write_text(json.dumps(runs[2:]))
    with pytest.raises(ValueError, match="Fewer"):
        verify(tmp_path, release, "test")
    history.write_text(json.dumps(runs))
    counts.write_text(
        json.dumps(dict(ng.streak(reports, item["day"], "test"), clean_nights=1))
    )
    with pytest.raises(ValueError, match="streak"):
        verify(tmp_path, release, "test")


def test_earliest_duplicate_is_fatal_even_if_the_last_14_are_clean():
    reports = [night(i) for i in range(3, 17)]
    reports.append(night(3, run="extra"))
    assert ng.streak(reports, reports[-2]["day"], "test")["clean_nights"] == 13


class Nightly(unittest.TestCase):
    def test_unique_dates_manual_runs_failures_and_retries(self):
        reports = [night(i) for i in range(14)]

        def series(extra):
            return ng.streak([extra, *reports[1:]], reports[-1]["day"], "test")

        result = series(reports[0])
        self.assertTrue(result["eligible_for_review"])
        self.assertEqual(result["unique_cases"], 14000)
        self.assertAlmostEqual(result["iid_upper95"], 0.000213958, places=7)
        for changed in (
            dict(attempt=2),
            dict(event="push"),
            dict(event="workflow_dispatch"),
            dict(clean=False),
            dict(source="old"),
            dict(run=reports[1]["run"]),
            dict(geometries=reports[2]["geometries"]),
            dict(candidates={}),
            dict(comparisons={}),
            dict(first=1),
        ):
            self.assertFalse(series(night(0, **changed))["eligible_for_review"])
        self.assertEqual(series(reports[3])["clean_nights"], 10)
        with self.assertRaises(ValueError):
            series(dict(reports[0], attempt=2))

    def test_refuse_mixed_run_reference_or_missing_platform(self):
        fg = ng.fg
        ref = json.loads(fg.REFERENCE.read_bytes())
        ref["nightly"] = dict(day=ng.EPOCH.isoformat())
        with self.assertRaises(ValueError):
            ng.compare(ref, {})
        # Use the pre-existing adaptive sample for this structural test.
        with patch.object(ng, "indices", return_value=fg.INDICES):
            candidate = deepcopy(ref)
            candidate["reference_sha256"] = "wrong"
            with self.assertRaisesRegex(ValueError, "Different frozen"):
                ng.compare(ref, {ng.ARM: candidate}, complete=False)
            candidate["run"] = "wrong"
            with self.assertRaisesRegex(ValueError, "Mixed builds"):
                ng.compare(ref, {ng.ARM: candidate}, complete=False)
            ref["rows"][0]["index"] += 1
            with self.assertRaisesRegex(ValueError, "Missing, changed"):
                ng.validate(ref, ng.ARM, ref["nightly"], reference=True)

    def test_date_index_is_disjoint_and_never_silently_backfilled(self):
        first = ng.indices("2026-12-21")
        self.assertEqual(first, range(1000000, 1001000))
        self.assertEqual(ng.indices("2026-12-22").start, first.stop)
        with self.assertRaises(ValueError):
            ng.indices("2026-12-20")
