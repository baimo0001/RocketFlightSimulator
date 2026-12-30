"""Fast-path selection must not change the requested physics or fixed-mesh contract."""

from copy import deepcopy
import os

import pytest

from rocket import accelerator
from rocket.kernel import integrate_flight
from rocket.motor import Motor, build_motor
from rocket.project import ProjectError
from tools.check_rigid import cases, compare_sections, compare_states, vehicle

native = pytest.mark.skipif(
    accelerator._rigid is None or os.environ.get("NEBULA_PURE_PYTHON") == "1",
    reason="requires the optional rigid-body extension",
)


@native
def test_six_dof_random_components_and_diagnostics():
    assert len(compare_sections(each=80)) == 4
    rows = compare_states(1024)
    assert sum(row["n"] for row in rows.values()) == 1024


@native
def test_six_dof_never_takes_the_twelve_state_fixed_stepper():
    p = cases()["single"]
    p["solver"]["method"] = "fixed-DOP853"
    flight = integrate_flight(p, build_motor(p))
    assert flight["fixed_fallback"] and flight["solver_id"] == "LSODA"
    assert flight["calc_path"] == "compiled"
    with pytest.raises(ProjectError, match="固定网格"):
        integrate_flight(p, build_motor(p), {"fixed_mesh": True})


def test_six_dof_pure_and_missing_extension(monkeypatch):
    p = cases()["single"]
    original = deepcopy(p)
    monkeypatch.setenv("NEBULA_PURE_PYTHON", "1")
    f = integrate_flight(p, build_motor(p), retain_samples=False)
    assert f["calc_path"] == "python"
    monkeypatch.delenv("NEBULA_PURE_PYTHON")
    monkeypatch.setattr(accelerator, "_rigid", None)
    g = integrate_flight(p, build_motor(p), retain_samples=False)
    assert p == original and f == g


@native
def test_refuses_unknown_and_alternative_models_and_bad_quaternions():
    import numpy as np

    d = vehicle(cases()["single"], {}).dynamics
    assert accelerator.bind_rigid(d, True) is None
    fast = accelerator.bind_rigid(d)
    with pytest.raises(ProjectError, match="四元数"):
        fast(0.0, np.zeros(13))
    with pytest.raises(ValueError):
        fast(0.0, np.zeros(12))
    d.reference_damping = True
    assert accelerator.bind_rigid(d) is None
    d.reference_damping = False
    d.mode = "A"
    assert accelerator.bind_rigid(d) is None


@native
def test_every_published_field_matches_the_python_reference(monkeypatch):
    p = cases()["single"]
    native = integrate_flight(p, build_motor(p))
    monkeypatch.setenv("NEBULA_PURE_PYTHON", "1")
    reference = integrate_flight(p, build_motor(p))
    assert len(native["samples"]) == len(reference["samples"])
    for a, b in zip(native["samples"], reference["samples"], strict=True):
        assert a.keys() == b.keys()
        for key, value in b.items():
            if value is None:
                assert a[key] is None
            else:
                assert a[key] == pytest.approx(value, rel=1.0e-10, abs=1.0e-10), key


@native
@pytest.mark.parametrize("case", ["single", "two"])
def test_custom_motor_callback_applies_to_the_whole_flight(monkeypatch, case):
    class CustomMotor(Motor):
        def at(self, t):
            thrust, propellant, pressure = super().at(t)
            return 0.85 * thrust, propellant, pressure

    p = cases()[case]
    motor = CustomMotor(**vars(build_motor(p)))
    actual = integrate_flight(p, motor, retain_samples=False)
    assert actual["calc_path"] == "python"
    if case == "two":
        assert actual["boosters"][0]["calc_path"] == "python"
    monkeypatch.setenv("NEBULA_PURE_PYTHON", "1")
    assert actual == integrate_flight(p, motor, retain_samples=False)


@pytest.mark.parametrize("backend", ["python", pytest.param("compiled", marks=native)])
def test_staged_drag_components_use_the_attached_stage_scale(monkeypatch, backend):
    monkeypatch.setenv("NEBULA_PURE_PYTHON", "1" if backend == "python" else "0")
    project = cases()["two"]
    project["body"].update(drag_scale=0.9, drag_model="geometry")
    project["boosters"][0]["drag_scale"] = 1.5
    flight = integrate_flight(project, build_motor(project))
    assert flight["calc_path"] == backend
    terms = ("friction", "nose_pressure", "nose_wave", "fin_pressure",
             "base", "launch_lug", "transition_pressure")
    for stage, scale in enumerate((1.5, 0.9), 1):
        sample = next(r for r in flight["samples"] if r["stage"] == stage and r["speed_m_s"] > 20)
        total = sum(sample["cd_" + k] for k in terms)
        assert total == pytest.approx(sample["cd_model"] * scale, abs=1.e-12)
        assert total == pytest.approx(sample["cd_body"], abs=1.e-12)
