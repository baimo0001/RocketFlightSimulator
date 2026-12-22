"""Only fabricated forecasts and cards exercise the offline GPS workflow."""

import json
from pathlib import Path

import pytest

from tools.research.gps_validation import HEADER, prediction, score, seal


def batch(n=50):
    rows = [
        dict(
            index=i + 1,
            east_m=i % 5 - 2,
            north_m=i // 5 - 4.5,
            apogee_m=210.0,
            solver_id="fixed-DOP853",
            fixed_fallback=False,
            status="landed",
            error=None,
            valid=i % 2 == 0,
        )
        for i in range(n)
    ]
    return dict(
        trials=rows,
        version="test",
        config=dict(trials=n, seed=7, risk_zones=[]),
        completed=n,
        requested=n,
        cancelled=False,
    )


def prepare(folder):
    roster = folder / "forecast.csv"
    roster.write_text(
        ",".join(HEADER)
        + "\nA,G,run.json\nB,G,run.json\nC,H,small.json\nD,H,small.json\n"
    )
    (folder / "run.json").write_text(json.dumps(batch()))
    (folder / "small.json").write_text(json.dumps(batch(3)))
    lock = folder / "forecast.lock.json"
    receipt = seal(roster, lock)
    cards = folder / "cards"
    cards.mkdir()
    return lock, receipt, cards


def observation(key="A", group="G", confirmation="gps"):
    return dict(
        tier="T0",
        motor="simulation",
        launch_mass_kg=0.25,
        record_id=key,
        configuration_id=group,
        role="validation",
        apogee_m=200,
        landing=dict(east_m=3, north_m=-4, confirmation=confirmation, uncertainty_m=1),
    )


def test_separate_outcomes_and_preserve_denominators(tmp_path):
    lock, receipt, cards = prepare(tmp_path)
    empty = score(lock, receipt, cards)
    assert empty["cards"] == empty["gps_n"] == 0
    assert empty["coverage95"] is None
    assert empty["landing_counts"] == {"missing_card": 4}
    for card in [
        observation(),
        observation("B", confirmation="unconfirmed"),
        observation("C", "H"),
    ]:
        (cards / (card["record_id"] + ".json")).write_text(json.dumps(card))
    out = score(lock, receipt, cards)
    a = out["records"]["A"]
    assert (a["east_error_m"], a["north_error_m"], a["horizontal_m"]) == (
        -3.0,
        4.0,
        5.0,
    )
    assert out["apogee_median_abs_pct"] == pytest.approx(5)
    assert out["landing_counts"] == {"gps": 2, "unconfirmed": 1, "missing_card": 1}
    assert out["coverage_n"] == 1 and out["records"]["C"]["inside95"] is None
    assert out["gps_by_configuration"] == {"G": 1, "H": 1}
    assert "horizontal_m" not in out["records"]["B"]
    assert json.loads(lock.read_bytes())["forecasts"]["A"]["in_scope"] == 25
    with pytest.raises(FileExistsError):
        seal(tmp_path / "forecast.csv", lock)
    lock.write_bytes(lock.read_bytes() + b" ")
    with pytest.raises(ValueError, match="指纹"):
        score(lock, receipt, cards)


@pytest.mark.parametrize(
    "edit", [dict(configuration_id="Z"), dict(role="calibration"), dict(record_id="X")]
)
def test_no_leakage_or_mismatched_ids(tmp_path, edit):
    lock, receipt, cards = prepare(tmp_path)
    path = cards / "wrong.json"
    path.write_text(json.dumps(observation() | edit))
    with pytest.raises(ValueError):
        score(lock, receipt, cards)
    path.write_text(json.dumps(observation()))
    (cards / "duplicate.json").write_bytes(path.read_bytes())
    with pytest.raises(ValueError, match="重复"):
        score(lock, receipt, cards)


def test_reject_invalid_batches_and_do_not_claim_sobol_coverage():
    report = batch()
    report["config"]["sampling"] = "sobol"
    assert prediction(json.dumps(report).encode())["ellipse"] is None
    for change in [dict(requested=51), dict(cancelled=True), dict(completed=40)]:
        with pytest.raises(ValueError):
            prediction(json.dumps(report | change).encode())
    report["trials"][-1]["status"] = "truncated"
    with pytest.raises(ValueError):
        prediction(json.dumps(report).encode())


def test_empty_template_cannot_count_as_a_flight(tmp_path):
    with pytest.raises(ValueError, match="登记为空"):
        seal(Path("examples/gps_validation/forecast.csv"), tmp_path / "lock.json")
