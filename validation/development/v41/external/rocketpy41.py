"""Separate RocketPy 1.14.0 process. No imports from RocketFlightSimulator."""

from importlib.metadata import version
import json
import math
from pathlib import Path
import sys

import numpy as np
from rocketpy import Environment, Flight, Function, GenericMotor, Rocket

from common import P, airframe, motor, motor_knots, polar, wind


def fixture(mode):
    if version("rocketpy") != P["rocketpy_version"]:
        raise ValueError("RocketPy must match the pinned version")
    env = Environment(elevation=P["altitude_m"], gravity=P["gravity_m_s2"])
    east, north = wind()
    env.set_atmospheric_model(type="custom_atmosphere", wind_u=east, wind_v=north)
    dry, _, ix, iz = motor(0)
    length = P["motor_length_m"]
    # GenericMotor assumes a solid cylinder. sqrt(2)*r exactly matches the two
    # moments of the common thin-shell input without changing its mass or CG.
    r = P["motor_diameter_m"] / 2
    equivalent = r if mode == "motor_inertia" else math.sqrt(2) * r
    propulsion = GenericMotor(
        thrust_source=np.array(motor_knots())[:, :2],
        burn_time=P["curve_s_n"][-1][0],
        chamber_radius=equivalent,
        chamber_height=length,
        chamber_position=length / 2,
        nozzle_radius=r,
        propellant_initial_mass=P["propellant_kg"],
        dry_mass=dry,
        center_of_dry_mass_position=length / 2,
        dry_inertia=(ix, ix, iz),
        interpolation_method="linear",
        nozzle_position=0,
    )
    size = P["length_m"]
    m, cg, i, k = airframe()
    rocket = Rocket(
        radius=P["diameter_m"] / 2,
        mass=m,
        inertia=(i, i, k),
        power_off_drag=P["drag_coefficient"],
        power_on_drag=P["drag_coefficient"],
        center_of_mass_without_motor=size - cg,
    )
    rocket.add_motor(propulsion, 0)
    rocket.add_nose(P["nose_length_m"], "conical", size)
    fins = rocket.add_trapezoidal_fins(
        n=P["fin_count"],
        root_chord=P["fin_root_m"],
        tip_chord=P["fin_tip_m"],
        span=P["fin_span_m"],
        sweep_length=P["fin_sweep_m"],
        position=size - P["fin_position_m"],
    )
    # Keep RocketPy's native surface force law, including each surface's local
    # velocity. Only the low-Mach slope and roll inputs are prescribed.
    if mode != "geometry":
        slope = polar(False)[0] - 2
        fins.clalpha = Function(slope)
        fins.clalpha_multiple_fins = fins.clalpha
        fins.cl = Function(lambda alpha, mach: slope * alpha, inputs=["alpha", "mach"])
        rocket.evaluate_center_of_pressure()
        rocket.evaluate_static_margin()
    # RocketPy multiplies the forcing derivative by its angle. Only that
    # product is identifiable in this synthetic coefficient experiment.
    drive = P["roll_moment"] if mode != "roll_off" else 0.0
    fins.roll_parameters = (Function(1.0), Function(P["roll_damping"]), drive)
    rocket.add_parachute(
        "Recovery",
        P["recovery_cd"] * P["recovery_area_m2"],
        "apogee",
        sampling_rate=100,
        lag=P["recovery_delay_s"],
        noise=(0, 0, 0),
    )
    return rocket, env


def run(mode, out):
    rocket, env = fixture(mode)
    samples = {}
    for key, t in (("initial", 0.0), ("mid", 0.75), ("burnout", 1.5)):
        m = rocket.total_mass(t)
        shift = rocket.center_of_mass(t) - rocket.center_of_dry_mass_position
        samples[key] = [
            m,
            P["length_m"] - rocket.center_of_mass(t),
            rocket.I_11(t) - m * shift**2,
            rocket.I_33(t),
        ]
    audit = dict(
        moments=samples,
        cp_m=P["length_m"] - rocket.cp_position(0),
        cna=rocket.total_lift_coeff_der(0),
        impulse_ns=rocket.motor.total_impulse,
        wind_enu_m_s=[env.wind_velocity_x(0), env.wind_velocity_y(0)],
        temperature_k=env.temperature(0),
        pressure_pa=env.pressure(0),
        gravity=env.gravity(0),
    )
    flight = Flight(
        rocket=rocket,
        environment=env,
        rail_length=P["rail_length_m"],
        inclination=90 - P["rail_tilt_deg"],
        heading=P["rail_azimuth_deg"],
        max_time=P["end_s"],
        max_time_step=P["rocketpy_step_s"] * (0.5 if mode == "half_step" else 1.0),
        rtol=1.0e-7,
        atol=1.0e-9,
        simulation_mode="6 DOF",
        equations_of_motion="standard",
        ode_solver="LSODA",
    )
    if not flight.parachute_events or not flight.impact_state.size or flight.t_final >= P["end_s"]:
        raise RuntimeError("incomplete RocketPy flight")
    deployed = float(flight.parachute_events[0][0]) + P["recovery_delay_s"]
    rows = np.asarray(flight.solution)
    heading = np.rad2deg(np.arctan2(flight.attitude_vector_x(0), flight.attitude_vector_y(0)))
    audit.update(
        azimuth_deg=heading,
        rail_m=flight.effective_1rl,
        rail_s=flight.out_of_rail_time,
        rail_m_s=flight.out_of_rail_velocity,
        apogee_m=flight.apogee - P["altitude_m"],
        peak_s=flight.apogee_time,
        deployment_s=deployed,
        landing_s=flight.t_final,
    )
    columns = np.column_stack(
        [
            rows[:, 0],
            rows[:, 3] - P["altitude_m"],
            rows[:, 1],
            rows[:, 2],
            np.linalg.norm(rows[:, 4:7], axis=1),
            rows[:, 6],
            np.deg2rad(flight.angle_of_attack.y_array),
            rows[:, 13],
            rows[:, 4],
            rows[:, 5],
            flight.attitude_vector_x.y_array,
            flight.attitude_vector_y.y_array,
            flight.attitude_vector_z.y_array,
        ]
    )
    np.savetxt(
        out / "0.csv",
        columns,
        delimiter=",",
        header="time,z,east,north,speed,vz,alpha_rad,roll,vx,vy,ax,ay,az",
        comments="",
    )
    (out / "audit.json").write_text(json.dumps(audit, indent=2, default=float, allow_nan=False) + "\n")


if __name__ == "__main__":
    for variant in sys.argv[2:]:
        path = Path(sys.argv[1]) / ("single-" + variant)
        path.mkdir()
        run(variant, path)
