"""The 2.0 reader validates methods and rejects unknown Monte Carlo fields."""

from copy import deepcopy
import json

import pytest

from rocket.dispersion import validate_config
from rocket.numerics import with_preset
from rocket.project import (
    ProjectError,
    default_project,
    load_project,
    save_project,
    validate_project,
    without_source_fields,
)


@pytest.mark.parametrize("mode", ["fast", "fixed", "reference"])
def test_file_format_and_round_trip(tmp_path, mode):
    project = with_preset(default_project(), mode)
    project["montecarlo"] = validate_config(
        dict(
            trials=128,
            numerical_preset="fixed",
            profile_sigma_m_s=0.25,
            sampling="sobol",
        )
    )
    project["solver"]["atol"] = 2e-9
    before = deepcopy(project)
    path = tmp_path / "project.json"
    save_project(project, path)
    raw = json.loads(path.read_bytes())
    assert raw["solver"]["method"] == "LSODA"
    assert raw["solver"].get("preset") == ("fixed" if mode == "fixed" else None)
    assert not (set(raw["montecarlo_options"]) & set(raw["montecarlo"]))
    assert raw["montecarlo"]["trials"] == 128
    assert raw["montecarlo_options"]["sampling"] == "sobol"
    assert load_project(path) == without_source_fields(raw) == before == project
    assert (
        without_source_fields(with_preset(raw, "fast"))["solver"]["method"] == "LSODA"
    )
    validate_project(raw)
    assert raw == json.loads(path.read_bytes())


def test_development_file_and_turning_off(tmp_path):
    p = with_preset(default_project(), "fixed")
    path = tmp_path / "project.json"
    path.write_text(json.dumps(p))
    save_project(load_project(path), path)
    assert json.loads(path.read_bytes())["solver"]["preset"] == "fixed"
    assert load_project(path) == p
    save_project(with_preset(load_project(path), "fast"), path)
    assert "preset" not in json.loads(path.read_bytes())["solver"]
    assert load_project(path) == with_preset(default_project(), "fast")


@pytest.mark.parametrize(
    "extra", [None, [], {"unexpected": True}, {"sampling": "sobol"}]
)
def test_invalid_or_duplicate_options_rejected(extra):
    p = default_project()
    p.update(montecarlo_options=extra, montecarlo={"sampling": "random"})
    with pytest.raises(ProjectError):
        validate_project(p)
