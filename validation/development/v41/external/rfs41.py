"""Regular product pipeline with the Python six-DOF integrator."""

from math import acos, degrees

from rocket.aerodynamics import stability_coefficients
from rocket.flight import simulate
from rocket.motor import build_motor
from rocket.project import default_project, validate_project

from common import P, motor_knots, wind


def project(serial, mode="matched"):
    p = default_project()
    body = p["body"]
    for k in (
        "length_m",
        "diameter_m",
        "nose_length_m",
        "fin_count",
        "fin_root_m",
        "fin_tip_m",
        "fin_span_m",
        "fin_sweep_m",
        "fin_position_m",
        "fin_thickness_m",
        "parts",
        "drag_coefficient",
    ):
        body[k] = P[k]
    body.update(nose_shape="conical", drag_model="constant", crossflow_enabled=False, drag_scale=1.0)
    x = P["length_m"] - P["motor_length_m"] / 2
    p["motor"].update(
        mode="curve",
        curve=motor_knots(),
        length_m=P["motor_length_m"],
        diameter_m=P["motor_diameter_m"],
        dry_mass_kg=P["motor_dry_kg"],
        propellant_mass_kg=P["propellant_kg"],
        position_m=x,
        propellant_position_m=x,
    )
    p["rigid_body"] = dict(
        roll_moment=0 if mode == "roll_off" else P["roll_moment"], roll_damping=P["roll_damping"]
    )
    p["wind"].update(mode="constant", speed_m_s=P["wind_speed_m_s"], direction_deg=P["wind_from_deg"])
    p["launch"].update(
        temperature_k=P["temperature_k"],
        altitude_m=P["altitude_m"],
        rail_tilt_deg=P["rail_tilt_deg"],
        rail_azimuth_deg=P["rail_azimuth_deg"],
        rail_length_m=P["rail_length_m"],
        variable_gravity=False,
        sea_level_pressure_pa=P["pressure_pa"],
    )
    p["recovery"].update(
        mode="apogee",
        delay_s=P["recovery_delay_s"],
        inflation_time_s=P["recovery_inflation_s"],
        area_m2=P["recovery_area_m2"],
        drag_coefficient=P["recovery_cd"],
    )
    step = P["rfs_step_s"] * (0.5 if mode == "half_step" else 1.0)
    p["solver"].update(
        method="LSODA",
        rtol=1.0e-8,
        atol=1.0e-10,
        max_step_s=step,
        max_time_s=P["end_s"],
        output_step_s=P["rfs_sample_s"],
    )
    p["attitude"].update(physics="standard", mode="B", max_step_s=step)
    if mode == "damping_off":
        p["attitude"].update(pitch_damping_factor=0.0, jet_damping_factor=0.0)
    if serial:
        p["boosters"] = [
            dict(
                dry_mass_kg=P["stage_structure_kg"] + P["stage_motor_dry_kg"],
                propellant_mass_kg=P["propellant_kg"],
                length_m=P["stage_length_m"],
                curve=[row[:2] for row in motor_knots()],
                separation_delay_s=P["separation_delay_s"],
                ignition_delay_s=P["ignition_delay_s"],
                separation_speed_m_s=P["separation_speed_m_s"],
                recovery_cda_m2=P["stage_cda_m2"],
                recovery_delay_s=P["recovery_delay_s"],
                recovery_inflation_s=P["recovery_inflation_s"],
                recovery_trigger="apogee",
                detached=dict(
                    cp_fraction=P["stage_cp_fraction"],
                    normal_cd=P["stage_normal_cd"],
                    axial_cd=P["drag_coefficient"],
                    roll_damping=P["roll_damping"],
                ),
            )
        ]
    validate_project(p)
    return p


def alpha(r):
    """Detached reports contain ENU velocities and the body axis instead of an angle."""
    if "alpha_deg" in r:
        return r["alpha_deg"]
    u, v = wind()
    ax = (
        r["axis_east"] * (r["velocity_east_m_s"] - u)
        + r["axis_north"] * (r["velocity_north_m_s"] - v)
        + r["axis_up"] * r["velocity_m_s"]
    )
    return degrees(acos(min(1.0, max(-1.0, ax / r["airspeed_m_s"])))) if r["airspeed_m_s"] > 1e-12 else 0.0


def run(name, mode):
    serial = name == "serial"
    p = project(serial, mode)
    motor = build_motor(p)
    data = simulate(p, motor)
    if data["status"] != "landed" or "compiled" in data["calc_path"]:
        raise ValueError(f"unexpected RFS result {data['status']} {data['calc_path']}")
    cna, cp = stability_coefficients(p["body"])
    if serial:
        cna, cp = stability_coefficients(
            dict(
                p["body"],
                length_m=P["length_m"] + P["stage_length_m"],
                fin_position_m=P["fin_position_m"] + P["stage_length_m"],
            )
        )
    return data, dict(
        cna=cna, cp_m=cp, impulse_ns=motor.total_impulse_ns, path=data["calc_path"], warnings=data["warnings"]
    )
