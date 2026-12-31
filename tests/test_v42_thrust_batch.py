from copy import deepcopy
import json
from pathlib import Path
import shutil
from statistics import mean, stdev

import numpy as np
import pytest

from rocket.motor import trapezoid
from rocket.project import load_project, ProjectError
from rocket.thrust_batch import read_batch, predict_batch, export_batch

ROOT = Path(__file__).resolve().parents[1] / "examples"
SOURCE = ROOT / "试车批次/batch.json"


def test_curve_conserves_average_impulse():
    batch = read_batch(SOURCE)
    time, force = np.array(batch["curve"]).T
    assert np.all(np.diff(time) > 0) and force[0] == force[-1] == 0
    times = [1.56, 1.5, 1.47]
    impulse = [
        23.7 * gain * duration / 1.5
        for gain, duration in zip([0.94, 1, 1.04], times, strict=True)
    ]
    assert time[-1] == pytest.approx(mean(times))
    assert batch["stats"]["duration_s"]["sd"] == pytest.approx(stdev(times))
    assert trapezoid(force, time) == pytest.approx(mean(impulse))
    assert batch["stats"]["impulse_ns"]["sd"] == pytest.approx(stdev(impulse))


@pytest.mark.parametrize(
    "bad", ["repeat", "few", "calibration", "mix", "mass", "temperature", "path"]
)
def test_manifest_rejects_invalid_data(tmp_path, bad):
    target = tmp_path / "data"
    shutil.copytree(SOURCE.parent, target)
    path = target / "batch.json"
    doc = json.loads(path.read_bytes())
    tests = doc["tests"]
    if bad == "repeat":
        tests[-1] = tests[0]
    if bad == "few":
        tests.pop()
    if bad == "mix":
        tests[-1]["batch"] = "x"
    if bad == "path":
        tests[0]["file"] = "../outside.csv"
    if bad == "calibration":
        tests[1]["calibration"] = ""
    if bad == "mass":
        doc["launch_mass_kg"] = [True]
    if bad == "temperature":
        tests[2]["temperature_c"] = float("nan")
    path.write_text(json.dumps(doc))
    with pytest.raises(ProjectError):
        read_batch(path)


def test_empirical_pairing_and_no_overwrite(tmp_path):
    p = load_project(ROOT / "飞控核对/六自由度单级.json")
    p["body"]["drag_model"] = "geometry"
    original = deepcopy(p)
    data = predict_batch(p, SOURCE)
    assert p == original
    a, b = data["scenarios"]
    assert a["diameter_m"] == 0 and b["diameter_m"] == 0.024
    assert a["peak_p05_p50_p95_m"][1] < b["peak_p05_p50_p95_m"][1]
    assert len(a["trials"]) == 6
    for x, y in zip(a["trials"], b["trials"], strict=True):
        r = data["tests"][x["test"] - 1]
        assert x["mass_factor"] * data["project_mass_kg"] == pytest.approx(
            x["launch_mass_kg"]
        )
        assert x["thrust_factor"] * data["stats"]["impulse_ns"][
            "mean"
        ] == pytest.approx(r["impulse_ns"])
        assert x["burn_time_factor"] * data["stats"]["duration_s"][
            "mean"
        ] == pytest.approx(r["duration_s"])
        assert x["thrust_factor"] == y["thrust_factor"]
    export_batch(data, tmp_path)
    assert "合成练习" in (tmp_path / "report.html").read_text(encoding="utf8")
    with pytest.raises(ProjectError):
        export_batch(data, tmp_path)
