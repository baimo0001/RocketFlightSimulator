"""Verify the signed decomposition against both original endpoint archives."""

import json
import pytest

from tools.research.deployment_attribution import (
    DATA,
    attribution,
    load_rows,
    report,
    ex,
)


def test_interaction_shared_and_time_split():
    # H and V have a 6 ms interaction. The two orders each get half.
    effects = {
        str(i): (
            20
            - (2 if i & 1 else 0)
            - (4 if i & 2 else 0)
            - (6 if i & 3 == 3 else 0)
            + (3 if i & 4 else 0)
        )
        / 1000
        for i in range(8)
    }
    effects["16"] = 0.0
    row = attribution(dict(errors=effects, wait=-0.002))
    assert row["phi_H_ms"] == pytest.approx(5)
    assert row["phi_V_ms"] == pytest.approx(7)
    assert row["phi_T_ms"] == pytest.approx(-3)
    assert row["clock_ms"] == pytest.approx(-1)
    assert row["span_H_ms"] == pytest.approx(6)


def test_substitutions_and_dop853():
    folder = DATA / "substitution"
    rows = load_rows(folder)
    result = report(rows)
    assert ex.matches(json.loads((folder / "summary.json").read_text()), result)
    assert [result[k]["n"] for k in result] == [31, 5, 112, 8, 120]
    plain = result["plain31"]
    assert [
        plain[k]["outside"] for k in ("original", "H", "V", "T", "HVT", "apogee")
    ] == [31, 0, 31, 31, 0, 0]
    assert plain["dop_H"]["outside"] == 0 and plain["dop_original"]["outside"] == 30
    assert plain["phi_H_ms"]["fraction"] == pytest.approx(0.965512, abs=1e-6)
    assert (
        result["plain112"]["H"]["outside"]
        == result["plain112"]["apogee"]["outside"]
        == 0
    )
    assert result["tumble5"]["H"]["outside"] == 2
    assert result["all120"]["H"]["newly_outside"] == 2
    assert result["all120"]["original"]["outside"] == 36
    for r in rows:
        assert r["phi_Vz_ms"] + r["phi_Vxy_ms"] == pytest.approx(r["phi_V_ms"])
        assert r["after_original_ms"] == pytest.approx(
            sum(r["phi_" + k + "_ms"] for k in "HVT") + r["after_HVT_ms"]
        )
