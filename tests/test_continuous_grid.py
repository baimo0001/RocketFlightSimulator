"""Exercise the release comparison on a small slice of archived native flights."""

import json
from pathlib import Path
import zipfile

import pytest

from tools.ci import continuous_grid as grid
from tools.ci import fixed_gust as fg
from tools.rules_dataset import digest


def test_full_range_and_no_scheduled_release_check():
    assert grid.CASES == range(1_003_000, 1_017_000)
    assert [i for block in grid.REF.values() for i in block] == list(grid.CASES)
    assert all(grid.PARTS[k] == grid.CASES for k in fg.PLATFORMS)
    workflows = Path(".github/workflows")
    assert not (workflows / "nightly-grid.yml").exists()
    assert not Path("tools/ci/nightly_grid.py").exists()
    for name in ("continuous-grid.yml", "parity.yml"):
        assert "schedule:" not in (workflows / name).read_text(encoding="utf-8")
    assert "uses: ./.github/workflows/continuous-grid.yml" in (workflows / "release.yml").read_text(
        encoding="utf-8"
    )


def test_fingerprint_tracks_frozen_content_and_normalizes_text(monkeypatch):
    import subprocess

    monkeypatch.setattr(
        subprocess, "check_output", lambda cmd: b"rocket/kernel.py\0rocket/sub/data\0"
    )
    content = {"rocket/kernel.py": b"one\n", "rocket/sub/data": b"\0\r\n"}
    monkeypatch.setattr(Path, "read_bytes", lambda p: content.get(p.as_posix(), b"x"))
    original = grid.fingerprint()
    content["rocket/kernel.py"] = b"one\r\n"
    assert grid.fingerprint() == original
    content["rocket/sub/data"] = b"\0\n"
    assert grid.fingerprint() != original
    content["rocket/sub/data"] = b"\0\r\n"
    content["rocket/kernel.py"] = b"two\n"
    assert grid.fingerprint() != original


def test_pairing_commit_and_reference_coverage(monkeypatch):
    # Only the test fixture combines the archived candidate and reference runs.
    indices = fg.INDICES[:8]
    ref = json.loads(fg.REFERENCE.read_bytes())
    parts, blocks = {}, {}
    for i, k in enumerate(grid.REF):
        block = slice(i * 2, i * 2 + 2)
        blocks[k] = indices[block]
        parts[k] = dict(ref, rows=ref["rows"][block])
    for name in fg.PLATFORMS:
        with zipfile.ZipFile(fg.ROOT / "native" / f"grid-{name}.zip") as z:
            data = json.loads(z.read(name + ".json"))
            parts[name] = dict(data, rows=data["rows"][:8])
    for part in parts.values():
        part.update(
            source="test",
            commit="test",
            run="7",
            attempt=1,
            rows_sha256=digest(part["rows"]),
        )
    monkeypatch.setattr(grid, "CASES", indices)
    monkeypatch.setattr(
        grid, "PARTS", {**blocks, **dict.fromkeys(fg.PLATFORMS, indices)}
    )

    def compare():
        return grid.compare(parts, "test", "test", "7", 1)

    result = compare()
    assert result["passed"] and len(result["comparisons"]) == 6
    for key, value in (
        ("run", "8"),
        ("commit", "other"),
        ("source", "different"),
        ("attempt", 2),
    ):
        with pytest.raises(ValueError, match="Mixed"):
            grid.compare(
                dict(
                    parts, **{"reference-1": dict(parts["reference-1"], **{key: value})}
                ),
                "test",
                "test",
                "7",
                1,
            )
    bad = parts["Windows-x64"]
    bad["rows"][0]["xy"][0] += 0.002
    with pytest.raises(ValueError, match="Missing, changed"):
        compare()
    bad["rows_sha256"] = digest(bad["rows"])
    result = compare()
    assert not result["passed"]
    assert result["comparisons"]["Windows-x64"]["failures"] == [indices[0]]
    del parts["reference-1"]
    with pytest.raises(ValueError, match="Missing"):
        compare()
