"""One segmented ENU translation/axis kernel for single flight and dispersion."""

import bisect
import math
import threading
from enum import Enum
from contextlib import nullcontext
import numpy as np
from scipy.integrate import solve_ivp
from scipy.optimize import brentq, minimize_scalar
from .models import build_models
from .recovery import COMMAND_MODES, RecoverySystem
from .project import ProjectError, without_source_fields
from .dynamics import FlightDynamics, unit
from .diagnostic_features import exposure_integrals
from .dense import batch_dense, sample_states
from . import capped
from .fixed import UnsafeFixedStep
from .numerics import tight_lsoda

_LSODA_LOCK = threading.RLock()  # ODEPACK's Fortran state is not reentrant across GUI threads.
_MAX_PERIOD_RETRIES = 16


def _refine_step(requested, limit, retries):
    """Keep the physical bound unchanged and ensure every rejected solve progresses."""
    # LSODA can return a step just over max_step. Repeating the same
    # initial-value problem with the same cap reproduces that overshoot.
    if retries >= _MAX_PERIOD_RETRIES:
        raise ProjectError("姿态积分步长多次收紧后仍超限，计算已停止。")
    new_step = limit if limit < requested else requested * 0.5
    # Resampling the segment can move the frequency maximum just beyond
    # each new cap. Leave room on the last retry and recheck the same bound.
    if retries == _MAX_PERIOD_RETRIES - 1:
        new_step = min(new_step, requested * 0.5)
    if not 0.0 < new_step < requested:
        raise ProjectError("姿态积分步长无法继续收紧，计算已停止。")
    return new_step


class FlightStatus(str, Enum):
    NO_LIFTOFF = "no_liftoff"
    FAILED_ASCENT = "failed_ascent"
    NO_RAIL_EXIT = "no_rail_exit"
    TRUNCATED = "truncated"
    MODEL_LIMIT = "model_limit"
    RAIL_EXIT = "rail_exit"
    APOGEE = "apogee"
    LANDED = "landed"
    TERRAIN_LIMIT = "terrain_limit"


def integrate_flight(
    project,
    motor,
    environment=None,
    cancel=None,
    models=None,
    retain_samples=True,
    ascent_only=False,
    initial_state=None,
    stop_at_rail_exit=False,
    observation_times=None,
):
    p = without_source_fields(project)
    env = environment or {}
    if 'boosters' in p:
        from .stages import Stack
        if models is not None or initial_state is not None:
            raise ProjectError('串联动力级仅支持从发射台起飞的内置模型。')
        if 'burn_time_factor' in env:
            from .burn_duration import apply_burn_duration
            motor, env = apply_burn_duration(motor, env)
        motor = Stack(p, motor, (environment or {}).get('burn_time_factor', 1.))
    if 'burn_time_factor' in env:
        from .burn_duration import apply_burn_duration

        motor, env = apply_burn_duration(motor, env)
    physics = p["attitude"]["physics"]
    if physics == "legacy16":
        if p["recovery"]["mode"] in COMMAND_MODES or p.get("separation", {}).get("enabled"):
            raise ProjectError("1.6 模型不支持上升定高、起飞后定时或分离回收，请切换到标准模型。")
        if observation_times is not None:
            raise ProjectError("1.6 模型只提供原版飞行结果，稠密观测拟合需切换到标准模型。")
        from .legacy16.kernel import integrate_flight as original

        fallback = p["solver"]["method"] == "fixed-DOP853"
        if fallback:
            p["solver"] = dict(p["solver"], method="LSODA")
        result = original(
            p, motor, env, cancel, models, retain_samples, ascent_only, initial_state, stop_at_rail_exit
        )
        result.update(physics=physics, calc_path="python", period_retries=None, period_caps=None,
                      state_dependent=False, fixed_fallback=fallback, friction_nodes=0,
                      solver_id=p["solver"]["method"] if result["nfev"] else "none")
        result["warnings"].insert(0, "1.6 模型仅供旧项目复现，保留旧事件处理及其局限。")
        return result
    if physics == "openrocket23" and p["attitude"]["mode"] != "B":
        raise ProjectError("OpenRocket 兼容模式需选择 B 档")

    run = _Flight(
        p, motor, env, cancel, models, initial_state, retain_samples, ascent_only, stop_at_rail_exit
    )
    try:
        status = run.advance(observation_times is not None)
    except UnsafeFixedStep as problem:
        # Forced research meshes must report a failure instead of substituting
        # a different solver. A public run can restart from ignition once.
        if not run.fixed or env.get("fixed_mesh"):
            raise
        run.check_cancel()
        run = _Flight(
            tight_lsoda(p), motor, env, cancel, models, initial_state, retain_samples,
            ascent_only, stop_at_rail_exit,
        )
        run.fixed_fallback = True
        run.warnings.append(f"{problem}。已丢弃固定网格轨迹，整次回退 LSODA 从点火重算。")
        status = run.advance(observation_times is not None)
    return run.result(status, observation_times)


class _Flight:
    """Per-flight state machine. Only accepted segments update phase diagnostics."""

    def __init__(
        self,
        p,
        motor,
        env,
        cancel,
        models,
        initial_state,
        retain_samples,
        ascent_only,
        stop_at_rail_exit,
    ):
        from .accelerator import bind, bind_rigid

        self.p, self.motor, self.env, self.cancel = p, motor, env, cancel
        self.retain_samples, self.ascent_only, self.stop_at_rail_exit = (
            retain_samples,
            ascent_only,
            stop_at_rail_exit,
        )
        self.launch, self.q, self.physics = p["launch"], p["solver"], p["attitude"]["physics"]
        self.custom = models is not None or initial_state is not None
        self.models = models or build_models(p, env)
        self.rigid = 'rigid_body' in p
        self.staged = 'boosters' in p
        self.terrain = None
        self.terrain_limit = False
        if 'terrain' in p:
            from dataclasses import replace
            from .terrain import GroundWind, Terrain
            self.terrain = Terrain(p['terrain'], self.launch['altitude_m'])
            self.models = replace(self.models, wind=GroundWind(self.models.wind, self.terrain))
        tilt, az = (
            math.radians(self.launch["rail_tilt_deg"]),
            math.radians(self.launch["rail_azimuth_deg"]),
        )
        self.rail = (math.sin(tilt) * math.sin(az), math.sin(tilt) * math.cos(az), math.cos(tilt))
        if "tilt_east_deg" in self.env or "tilt_north_deg" in self.env:
            self.rail = unit(
                math.tan(math.radians(self.env.get("tilt_east_deg", 0.0))),
                math.tan(math.radians(self.env.get("tilt_north_deg", 0.0))),
                1.0,
            )
        self.state = np.array([0.0] * 6 + list(self.rail) + [0.0] * 3)
        if self.rigid:
            from .rigid import initial
            q = initial(self.rail, p['rigid_body'].get('roll_deg', 0.))
            self.state = np.array([0.]*6 + list(q) + [0.]*3)
            if initial_state is not None and len(initial_state) not in (6, 13):
                raise ProjectError('六自由度初值需要位置、速度，以及可选的四元数和机体系角速度。')
        self.rail_exited = initial_state is not None
        if initial_state is not None:
            self.state[: len(initial_state)] = initial_state
        self.deployments = {}
        self.separation_enabled = p.get("separation", {}).get("enabled", False)
        self.release_state = self.upper_release_state = self.post_release_state = None
        self.events = []
        self.separation_checks, self.post_stage_states = [], {}
        self.segments = []
        self.phases = []
        self.warnings = []
        driver = FlightDynamics
        if self.staged:
            from .stages import StagedDynamics
            driver = StagedDynamics
            self.dropped, self.spent, self.ignited = {}, set(), set()
        self.dynamics = driver(
            self.p, self.motor, self.env, self.models, self.rail, self.deployments
        )
        if self.rigid:
            self.fast = bind_rigid(self.dynamics, self.custom)
        else:
            self.fast = None if self.staged or self.terrain else bind(self.dynamics, self.custom)
        self.solvers = {}
        self.used_compiled = False
        self.period_caps = self.period_retries = 0
        self.friction_nodes = 0
        # The public preset falls back. Explicit research runs must never silently
        # substitute a different solver when the compiled backend is unavailable.
        requested = self.q["method"] == "fixed-DOP853"
        strict = self.env.get("fixed_mesh", False)
        self.fixed = False
        if not self.rigid and (requested or strict) and self.fast and self.physics == "standard":
            from . import _point

            self.fixed = hasattr(_point, "friction_signals")
        if strict and not self.fixed:
            raise ProjectError("固定网格实验仅适用于当前编译版的标准 B 档内置模型")
        self.fixed_fallback = requested and not self.fixed
        if self.fixed_fallback:
            self.q = dict(self.q, method="LSODA")
            self.warnings.append("固定网格仅支持当前编译版标准 B 内置模型，本次回退 LSODA。")
        if self.rigid or self.staged or self.terrain:
            prefix = "六自由度" if self.rigid else "4.0 扩展"
            self.warnings.append(prefix+"模型用于数值研究，未通过独立实飞验证。")
        self.start = self.dynamics.evaluate(0.0, self.state, True, True)
        # All six-DOF output uses the initial loaded CG as zero. A supplied
        # free-flight state is already in the caller's reference frame.
        self.launch_cg_height = 0.
        if self.rigid and initial_state is None:
            length = self.motor.length if self.staged else p['body']['length_m']
            self.launch_cg_height = (length - self.start['mass'].cg_m) * self.rail[2]
        self.chutes = (
            self.models.recovery.chutes
            if hasattr(self.models.recovery, "chutes")
            else RecoverySystem(self.p["recovery"]).chutes
        )
        self.diag = _Diagnostics(
            self.p, self.dynamics, self.deployments, self.chutes, self.start, self.state
        )
        self.event("ignition", 0.0, self.state)
        self.check_cancel()
        self.end = self.q["max_time_s"]
        self.knots = (self.motor.boundaries if self.staged else
                      sorted(set(map(float, self.motor.time)) | {self.motor.burnout_time}))
        self.lift = 0.0 if initial_state is not None else None
        if self.lift is None:
            self.lift = self.liftoff_time()
        self.t = 0.0
        self.apogee = None
        self.powered_peak = None
        self.landed = False
        self.out_of_range = False
        self.burnout_recorded = False
        self.nfev = 0
        # Arm only after the state crosses a positive displacement, not at a time seam.
        self.clearance = 1e-6
        self.airborne = self.state[2] > self.clearance
        self.descending_start = self.airborne and self.state[5] <= 0
        self.failed_ascent = False
        self.command_times = {}
        self.trigger_reason = self.trigger_altitude = None
        self.command_timer = math.inf
        self.height_command_time = math.inf
        self.confirmation_time = self.confirmation_altitude = None
        self.sensor = None
        self.ascent_threshold = None
        primary = self.chutes[0] if self.chutes else None
        if self.lift is not None and primary and primary.mode in COMMAND_MODES:
            config = p["recovery"]
            detected = self.lift + config["liftoff_delay_s"]
            self.command_timer = primary.command_deadline(detected, self.motor.burnout_time)
            if primary.mode == "ascent_altitude":
                bias = config["sensor_bias_m"] + env.get("sensor_bias_m", 0.0)
                self.ascent_threshold = primary.deploy_altitude_m - bias
                if env.get("probe_sensor"):
                    self.command_timer = math.inf
        if self.lift is not None and primary:
            config = p["recovery"]
            passive = (primary.mode == "apogee" and config.get("sample_hz", 0.) > 0
                       and (retain_samples or env.get("record_sensor")))
            if passive or (primary.mode == "ascent_altitude" and (
                    config["sample_hz"] or config["time_gain_m_s"] or config["static_pressure_cp"]
                    or env.get("static_pressure_cp_offset")
                    or env.get("probe_sensor"))):
                from .trigger_sensor import HeightSensor

                self.sensor = HeightSensor(config, self.lift, primary.deploy_altitude_m, env, retain_samples,
                                           dynamics=self.dynamics)
        # OpenRocket 23.09 identifies the peak after a 1 cm drop. Keep the true
        # peak in the output and expose a separate recovery trigger timestamp.
        self.detect_peak = self.physics == "openrocket23" and any(
            c.mode == "apogee" for c in self.chutes
        )
        self.recovery_peak = None
        self.peak_z = None

    def check_cancel(self):
        if self.cancel is not None and self.cancel.is_set():
            raise ProjectError("计算已取消")

    @property
    def ground_depth(self):
        # Until rail exit a vehicle sliding backwards is stopped by its tail.
        return self.launch_cg_height if self.rail_exited else 0.

    def reported(self, value, contact=False):
        if self.terrain:
            fields = self.terrain.fields(value, self.launch_cg_height)
        elif self.rigid:
            z = float(value[2])
            fields = dict(altitude_m=z, ground_m=-self.launch_cg_height,
                          agl_m=max(0., z + self.launch_cg_height))
        else:
            return {}
        if contact and self.rigid and self.rail_exited:
            fields.update(altitude_m=fields['ground_m'], agl_m=0.)
        return fields

    def event(self, name, time, value):
        self.events.append(
            dict(
                event=name,
                time_s=float(time),
                altitude_m=max(0.0, float(value[2])),
                velocity_m_s=float(value[5]),
                speed_m_s=math.sqrt(sum(float(v) ** 2 for v in value[3:6])),
            )
        )
        if self.terrain or self.rigid:
            self.events[-1].update(self.reported(value, name == "landing"))
        if self.separation_enabled or self.staged or self.terrain:
            self.events[-1].update(east_m=float(value[0]), north_m=float(value[1]))
        if name == "burnout":
            self.diag.sm_points["burnout_static_margin_cal"] = self.diag.margin(
                self.dynamics.evaluate(time, value, not self.rail_exited, True)
            )
        if name == "rail_exit":
            if self.rigid:
                self.state[12] = math.radians(self.p["rigid_body"].get("spin_deg_s", 0.))
            # Evaluate before releasing the guide: A must not erase exit AoA.
            detail = self.dynamics.evaluate(time, value, True, True)
            wind = self.models.wind.velocity(time, tuple(map(float, value[:3])))
            wind_speed = math.sqrt(sum(float(v) ** 2 for v in wind))
            ground_speed = self.events[-1]["speed_m_s"]
            self.diag.rail_diagnostics.update(
                rail_exit_alpha_deg=math.degrees(detail["alpha"]),
                rail_exit_static_margin_cal=(detail["coefficients"].cp_m - detail["mass"].cg_m)
                / self.p["body"]["diameter_m"],
                rail_exit_wind_speed_m_s=wind_speed,
                rail_exit_wind_speed_ratio=wind_speed / ground_speed if ground_speed > 1e-9 else None,
            )
        if name in ("deployment", "main_deployment"):
            detail = self.dynamics.evaluate(time, value, False, True)
            prefix = "deployment" if name == "deployment" else "main_deployment"
            horizontal = math.hypot(float(value[3]), float(value[4]))
            self.diag.deployment_diagnostics.update(
                {
                    prefix + "_speed_m_s": self.events[-1]["speed_m_s"],
                    prefix + "_airspeed_m_s": detail["speed"],
                    prefix + "_flight_path_angle_deg": (
                        math.degrees(math.atan2(float(value[5]), horizontal))
                        if self.events[-1]["speed_m_s"] > 1e-9
                        else None
                    ),
                    prefix + "_time_s": float(time),
                }
            )

    def liftoff_time(self):
        def surplus(t):
            return self.dynamics.evaluate(self.attached_time(t), self.state, True, True)["rail_acceleration"]

        last = 0.0
        last_force = surplus(0.0)
        for node in sorted(
            set(
                self.knots
                + [0.5 * (a + b) for a, b in zip(self.knots[:-1], self.knots[1:], strict=True)]
            )
        ):
            if node == 0:
                continue
            if self.staged and node > min(self.motor.releases[0], self.motor.stops[0]):
                break
            force = surplus(node)
            if force > 0:
                return brentq(surplus, last, node, xtol=1e-13) if last_force <= 0 else last
            last, last_force = node, force
        return None

    def due(self, chute):
        command = self.command_times.get(chute.name)
        if command is None and chute.mode in COMMAND_MODES:
            command = min(self.command_timer, self.height_command_time)
        return chute.scheduled_time(
            self.recovery_peak if self.detect_peak else self.apogee,
            self.motor.burnout_time,
            self.p["motor"]["ejection_delay_s"],
            command,
        )

    def command_recovery(self, reason):
        self.command_times["primary"] = self.t
        self.trigger_reason = reason
        self.trigger_altitude = float(self.state[2])
        self.event("recovery_trigger_command", self.t, self.state)

    def confirm_height(self):
        self.confirmation_time = self.t
        self.confirmation_altitude = float(self.state[2])
        self.height_command_time = self.t + self.p["recovery"]["filter_delay_s"]
        if self.height_command_time > self.t:
            self.event("recovery_threshold_confirmed", self.t, self.state)
        else:
            self.command_recovery("ascent_altitude")

    def armed_for_ascent(self):
        return (
            self.ascent_threshold is not None
            and self.confirmation_time is None
            and "primary" not in self.command_times
            and self.rail_exited
            and self.burnout_recorded
            and self.apogee is None
            and not self.descending_start
        )

    def update_command(self, chute):
        if not self.rail_exited or not self.burnout_recorded or self.t < self.motor.burnout_time:
            return
        # A frame before unlock can prime the average but cannot confirm the threshold.
        if self.armed_for_ascent() and self.state[5] > 0:
            reached = (self.sensor.confirmed_at is not None if self.sensor is not None
                       else self.state[2] >= self.ascent_threshold - 1e-8)
            if reached:
                self.confirm_height()
        if chute.name in self.command_times:
            return
        # The backup timer can preempt a confirmed height whose filter output
        # is still pending. Whichever issues the command first latches it.
        if (self.height_command_time <= min(self.t + 1e-9, self.end)
                and self.height_command_time <= self.command_timer + 1e-9):
            self.command_recovery("ascent_altitude")
        elif self.command_timer <= min(self.t + 1e-9, self.end):
            self.command_recovery("liftoff_timer" if chute.mode == "liftoff_timer" else "fallback_timer")

    def check_handoff(self):
        """A change of reference point can cross a boundary without a continuous root."""
        if self.terrain and self.terrain.edge(self.t, self.state) < 0.:
            self.terrain_limit = True
            self.event("terrain_limit", self.t, self.state)
            return True
        ground = (self.terrain.height(*self.state[:2]) if self.terrain else 0.) - self.ground_depth
        if self.state[2] <= ground:
            self.landed = True
            if ground-self.state[2] > 1.e-6:
                self.warnings.append("分离瞬间主段重心低于地形，按当前位置的地面高程记录接触。")
            self.state[2] = ground
            self.event("landing", self.t, self.state)
            return True
        if self.launch["altitude_m"] + self.state[2] >= 20000.:
            self.out_of_range = True
            self.event("model_limit", self.t, self.state)
            return True
        return False

    def advance(self, observe):
        if self.lift is None:
            status = "no_liftoff"
            self.t = min(self.end, min(self.motor.stops[0], self.motor.releases[0]) if self.staged
                         else self.motor.duration)
            if self.staged and self.t >= self.motor.stops[0]:
                self.event('stage_1_burnout', self.t, self.state)
            self.warnings.append("推力未克服重量，未起飞、未离轨。")
        elif self.lift >= self.end:
            status = "truncated"
            self.t = self.end
        else:
            self.t = float(self.lift)
            self.event("liftoff", self.t, self.state)
            if not self.rail_exited and self.launch["rail_length_m"] == 0:
                self.rail_exited = True
                self.event("rail_exit", self.t, self.state)
            while (
                self.t < self.end - 1e-10
                and not self.landed
                and not self.out_of_range
                and not (self.stop_at_rail_exit and self.rail_exited)
            ):
                self.check_cancel()
                self.update_deployments()
                if self.landed or self.terrain_limit or self.out_of_range:
                    break
                if self.ascent_only and self.apogee is not None:
                    break  # a separation impulse may reverse vertical velocity
                target = self.next_boundary()
                phase = self.phase()
                if not self.phases or self.phases[-1]["phase"] != phase:
                    self.phases.append(dict(phase=phase, time_s=self.t))
                on_rail = not self.rail_exited
                functions, names = self.events_for_segment(on_rail)
                sol, times, values, details, rotational = self.solve(
                    target, phase, on_rail, functions, names
                )
                self.diag.accept(self.t, sol, times, values, details, on_rail, rotational)
                if self.retain_samples or observe:
                    self.segments.append((self.t, float(sol.t[-1]), sol.sol, on_rail))
                if self.transition(sol, details, names):
                    break
            # A command or delayed actuator may be due exactly at the output
            # horizon. There is no next segment to latch it in that case.
            if (
                self.t == self.end
                and not self.landed
                and not self.out_of_range
                and not self.terrain_limit
                and not self.failed_ascent
                and (self.staged or self.rigid or self.terrain
                     or self.chutes and self.chutes[0].mode in COMMAND_MODES)
            ):
                self.update_deployments()
            status = self.terminal_status()
        return status

    def update_deployments(self):
        if self.staged:
            from .stages import stage_events
            stage_events(self)
            if self.landed or self.terrain_limit or self.out_of_range:
                return
        reached = self.t if self.staged else min(self.end, self.t + 1e-9)
        if not self.burnout_recorded and self.motor.burnout_time <= reached:
            self.event("burnout", self.motor.burnout_time, self.state)
            self.burnout_recorded = True
        if self.staged and not self.burnout_recorded:
            return
        for chute in self.chutes:
            if chute.name in self.deployments:
                continue
            if chute.mode in COMMAND_MODES and chute.name not in self.command_times:
                self.update_command(chute)
                if chute.name not in self.command_times:
                    continue
            if (
                chute.mode == "altitude"
                and (self.apogee is not None or self.descending_start)
                and self.state[2] <= chute.deploy_altitude_m + 1e-8
            ):
                self.command_times.setdefault(chute.name, self.t)
            if chute.name == "main" and "primary" not in self.deployments:
                continue
            if self.due(chute) <= min(self.t + 1e-9, self.end):
                if self.p["attitude"]["mode"] == "A":
                    self.state[6:9] = self.dynamics.evaluate(
                        self.t, self.state, not self.rail_exited, True
                    )["axis"]
                self.deployments[chute.name] = self.t
                if not self.rigid:
                    self.state[9:12] = 0.0
                self.event(
                    "deployment" if chute.name == "primary" else "main_deployment", self.t, self.state
                )
                if chute.name == "primary" and self.separation_enabled:
                    from .separation import release_payload

                    release_payload(self)
                    if self.release_state is not None or self.upper_release_state is not None:
                        self.post_release_state = self.state.copy()
                    if self.landed or self.terrain_limit or self.out_of_range:
                        return

    def next_boundary(self):
        candidates = [self.end]
        i = bisect.bisect_right(self.knots, self.t + 1e-9)
        if self.staged:
            # A physical handoff cannot be coalesced with a nearby curve node.
            candidates.extend(t for t in (*self.motor.releases, *self.motor.starts, *self.motor.stops)
                              if self.t < t <= self.end)
        if i < len(self.knots):
            candidates.append(self.knots[i])
        for chute in self.chutes:
            if chute.name in self.deployments:
                finish = self.deployments[chute.name] + chute.inflation_time_s
                if finish > self.t + 1e-9:
                    candidates.append(finish)
            elif chute.name == "primary" or "primary" in self.deployments:
                scheduled = (
                    min(self.command_timer, self.height_command_time)
                    if chute.mode in COMMAND_MODES and chute.name not in self.command_times
                    else self.due(chute)
                )
                if scheduled > self.t + 1e-9:
                    candidates.append(scheduled)
        return min(candidates)

    def phase(self):
        inflating = any(
            at <= self.t < at + chute.inflation_time_s - 1e-8
            for chute in self.chutes
            for at in [self.deployments.get(chute.name, math.inf)]
        )
        if not self.rail_exited:
            return "rail"
        if inflating:
            return "inflation"
        if self.deployments and self.apogee is None and not self.descending_start and self.state[5] > 0:
            return "recovery_ascent"
        if self.deployments or (self.apogee is not None and not self.chutes):
            return "descent"
        if self.apogee is not None:
            return "delay"
        if self.staged:
            i = self.motor.index(self.t)
            return 'boost' if self.motor.starts[i] <= self.t < self.motor.stops[i] else 'coast'
        return "boost" if self.t < self.motor.burnout_time else "coast"

    def events_for_segment(self, on_rail):
        functions = []
        names = []

        def add(name, function, direction):
            function.terminal = True
            function.direction = direction
            functions.append(function)
            names.append(name)

        if self.terrain:
            add("terrain_limit", lambda ti, yi: self.terrain.edge(ti, yi), -1)
        if self.airborne:
            depth = self.ground_depth
            add("landing", lambda ti, yi: (self.terrain.clearance(ti, yi, depth)
                                           if self.terrain else yi[2] + depth), -1)
        else:
            add("clearance", lambda ti, yi: yi[2] - self.clearance, 1)
            add("failed_ascent", lambda ti, yi: yi[2] + self.clearance, -1)
        add("model_limit", lambda ti, yi: 20000 - self.launch["altitude_m"] - yi[2], -1)
        if on_rail:
            add(
                "rail_exit",
                lambda ti, yi: yi[0] * self.rail[0]
                + yi[1] * self.rail[1]
                + yi[2] * self.rail[2]
                - self.launch["rail_length_m"],
                1,
            )
        if (
            self.detect_peak
            and self.peak_z is not None
            and self.recovery_peak is None
            and self.peak_z > 0.01
        ):
            add("recovery_trigger", lambda ti, yi: yi[2] - (self.peak_z - 0.01), -1)
        if self.airborne and not self.descending_start and self.apogee is None:
            if self.staged and self.motor.starts[-1] <= self.t < self.motor.burnout_time:
                # A shallow descent during the final thrust ramp can be temporary.
                add("powered_peak", lambda ti, yi: yi[5], -1)
                functions[-1].terminal = False
            elif self.sensor is None and self.armed_for_ascent():
                # Both crossings of a near-apex height can fall in one step.
                # Stop at the first of reaching height or losing upward speed.
                # A one-second scale converts velocity to a distance; only the
                # sign matters. np.maximum also handles the fixed solver's batch.
                add(
                    "ascent_or_apogee",
                    lambda ti, yi: np.maximum(yi[2] - self.ascent_threshold, -yi[5]),
                    1,
                )
            else:
                add("apogee", lambda ti, yi: yi[5], -1)
        for chute in self.chutes:
            if (
                chute.name not in self.deployments
                and chute.mode == "altitude"
                and chute.name not in self.command_times
                and (self.apogee is not None or self.descending_start)
                and self.state[2] > chute.deploy_altitude_m
            ):
                add(
                    "altitude_" + chute.name,
                    lambda ti, yi, height=chute.deploy_altitude_m: yi[2] - height,
                    -1,
                )
        return functions, names

    def integrate(self, rhs, target, phase, on_rail, functions, names, step, rtol, atol):
        if (
            self.physics == "openrocket23"
            and phase == "descent"
            and not on_rail
            and len(self.deployments) == len(self.chutes) > 0
            and self.t >= self.motor.duration
            and self.state[5] <= 0
            and not self.custom
        ):
            from .recovery23 import descent

            self.solvers["descent23"] = None
            wind = self.models.wind
            gust_step = wind.step if getattr(wind, "gusts", ()) else None
            sol = descent(rhs, self.t, target, self.state, names, self.check_cancel,
                          gust_step_s=gust_step, max_step_s=step)
        elif self.fixed:
            from .fixed import solve

            wind = self.models.wind
            gust_step = wind.step if getattr(wind, "gusts", ()) else None
            self.solvers["fixed-DOP853"] = None
            self.used_compiled = True
            # Sum both full areas as a conservative bound during main/drogue overlap.
            full_cda = sum(c.area_m2 * c.drag_coefficient for c in self.chutes
                           if c.name in self.deployments)
            sol = solve(self.fast.__self__, self.t, target, self.state, functions, on_rail,
                        phase, step, gust_step, self.check_cancel,
                        refine=self.env.get("mesh_refine", 1), full_cda=full_cda)
        elif (self.fast and not on_rail and not self.rigid and self.physics == "standard"
              and self.q["method"] == "RK45" and target - self.t > 3 * step
              and capped.supported(functions)):
            self.solvers["RK45"] = None
            sol = capped.solve(self.fast.__self__, rhs, self.t, target, self.state,
                               functions, step, rtol, atol, self.check_cancel)
        else:
            self.solvers[self.q["method"]] = None
            with _LSODA_LOCK if self.q["method"] == "LSODA" else nullcontext():
                sol = solve_ivp(
                    rhs,
                    (self.t, target),
                    self.state,
                    method=self.q["method"],
                    dense_output=True,
                    events=functions,
                    max_step=step,
                    rtol=rtol,
                    atol=atol,
                )
        self.nfev += sol.nfev
        self.check_cancel()
        if not sol.success:
            raise ProjectError("飞行积分未收敛：" + sol.message)
        if self.terrain and "landing" in names:
            self.terrain.first_contact(sol, names.index("landing"), self.ground_depth)
        if self.fast and not self.rigid and not self.fixed and self.q["method"] == "RK45":
            sol.sol = batch_dense(sol.sol)
        return sol

    def scan_height(self, sol, names):
        """Consume frames only after a step-size retry can no longer discard the segment."""
        if (self.sensor is None or self.confirmation_time is not None
                or "primary" in self.command_times or self.apogee is not None or self.descending_start):
            return False
        unlock = self.motor.burnout_time
        if not self.rail_exited:
            exiting = "rail_exit" in names and len(sol.t_events[names.index("rail_exit")])
            unlock = max(unlock, float(sol.t[-1])) if exiting else math.inf
        hit = self.sensor.scan(sol, unlock, on_rail=not self.rail_exited)
        if hit is None or hit >= float(sol.t[-1]) - 8*math.ulp(max(1., float(sol.t[-1]))):
            return False
        from .trigger_sensor import clip_segment

        clip_segment(sol, hit)
        return True

    def solve(self, target, phase, on_rail, functions, names):
        calls = 0

        def rhs(ti, yi):
            nonlocal calls
            calls += 1
            if calls % 64 == 0:
                self.check_cancel()
            if self.staged and ti >= target and target in self.motor.releases:
                ti = math.nextafter(target, -math.inf)
            if self.fast and not on_rail:
                return self.fast(ti, yi)
            return self.dynamics.evaluate(ti, yi, on_rail)

        step = self.q["max_step_s"]
        if self.p["attitude"]["mode"] == "B" and not self.deployments and not on_rail:
            step = min(step, self.p["attitude"]["max_step_s"])
        rotational = self.p["attitude"]["mode"] == "B" and not self.deployments and not on_rail
        if rotational and self.diag.max_frequency > 0:
            cap = 0.99 * math.pi / (10 * self.diag.max_frequency)
            self.period_caps += int(cap < step)
            step = min(step, cap)
        rtol, atol = self.q["rtol"], self.q["atol"]
        # A ballistic descent still integrates angular motion. With the
        # compatibility loads, LSODA's default local error budget can
        # accumulate millimetre-scale lateral drift after the apex.
        if (
            self.physics == "openrocket23"
            and phase == "descent"
            and rotational
            and not self.chutes
            and self.q["method"] == "LSODA"
        ):
            rtol, atol = min(rtol, 1e-10), min(atol, 1e-12)
        retries = 0
        while True:
            sol = self.integrate(rhs, target, phase, on_rail, functions, names, step, rtol, atol)
            times = np.unique(np.r_[sol.t, (sol.t[:-1] + sol.t[1:]) / 2])
            values = sol.sol(times)
            if self.fast and not on_rail:
                self.used_compiled = True
                details = [
                    self.fast(self.attached_time(float(ti)), value, True)
                    for ti, value in zip(times, values.T, strict=True)
                ]
            else:
                details = [
                    self.dynamics.evaluate(self.attached_time(float(ti)), value, on_rail, True)
                    for ti, value in zip(times, values.T, strict=True)
                ]
            frequency = (
                max(self.diag.max_frequency, max(d["natural_frequency"] for d in details))
                if rotational
                else self.diag.max_frequency
            )
            if (
                rotational
                and frequency > 0
                and max(np.diff(sol.t), default=0.0) > 0.99 * math.pi / (10 * frequency) * (1 + 1e-10)
            ):
                # Re-integrate this segment before accepting it if a new
                # q maximum tightened T_n/20. No invalid step is retained.
                self.check_cancel()
                step = _refine_step(step, 0.99 * math.pi / (10 * frequency), retries)
                retries += 1
                self.period_retries += 1
                continue
            if self.scan_height(sol, names):
                hit = float(sol.t[-1])
                i = np.searchsorted(times, hit, side="left")
                value = sol.y[:, -1]
                last = (self.fast(hit, value, True) if self.fast and not on_rail
                        else self.dynamics.evaluate(hit, value, on_rail, True))
                times = np.r_[times[:i], hit]
                values = np.column_stack((values[:, :i], value))
                details = details[:i] + [last]
                if rotational:
                    frequency = max(self.diag.max_frequency, max(d["natural_frequency"] for d in details))
            self.friction_nodes += len(getattr(sol, "friction_nodes_s", ()))
            self.diag.max_frequency = frequency
            if rotational:
                self.diag.max_period_fraction = max(
                    self.diag.max_period_fraction,
                    max(np.diff(sol.t), default=0.0) * frequency / (2 * math.pi),
                )
            return sol, times, values, details, rotational

    def segment_event(self, sol, names):
        triggered = None
        for i, times in enumerate(sol.t_events):
            if not len(times):
                continue
            if names[i] == "powered_peak":
                for t, state in zip(times, sol.y_events[i], strict=True):
                    if self.powered_peak is None or state[2] > self.powered_peak[1][2]:
                        self.powered_peak = float(t), state.copy()
                        self.diag.peak_height = max(self.diag.peak_height, float(state[2]))
            elif triggered is None:
                triggered = names[i]
        if (triggered is None and self.powered_peak is not None and self.apogee is None
                and self.t == self.motor.burnout_time and self.state[5] <= 0.):
            return "apogee"
        return triggered

    def record_apogee(self):
        if self.staged and self.t < self.motor.starts[-1]:
            raise ProjectError("末级点火前已到达最高点，超出连续上升分级模型范围。")
        time, state = self.t, self.state
        if self.powered_peak is not None and self.powered_peak[1][2] > state[2]:
            time, state = self.powered_peak
        self.apogee = time
        self.peak_z = float(state[2])
        self.event("apogee", time, state)

    def transition(self, sol, details, names):
        previous = self.t
        self.t = float(sol.t[-1])
        self.state = sol.y[:, -1].copy()
        if self.rigid:
            from .rigid import normalized
            self.state[6:10] = normalized(self.state[6:10])
        else:
            self.state[6:9] = unit(*self.state[6:9])
            if self.p["attitude"]["mode"] == "A" and not self.deployments:
                self.state[6:9] = details[-1]["axis"]
            self.state[9:12] -= np.dot(self.state[9:12], self.state[6:9]) * self.state[6:9]
        triggered = self.segment_event(sol, names)
        if (triggered is None and self.sensor is not None and self.sensor.confirmed_at == self.t
                and self.armed_for_ascent()):
            # A confirmed frame is an event even a few ulps after a motor knot.
            triggered = "ascent_altitude"
        if triggered == "ascent_or_apogee":
            triggered = "ascent_altitude" if self.state[5] > 1e-8 else "apogee"
        if triggered == "clearance":
            self.airborne = True
        elif triggered == "failed_ascent":
            self.failed_ascent = True
            return True
        elif triggered and triggered.startswith("altitude_"):
            self.command_times[triggered[9:]] = self.t
        elif triggered == "ascent_altitude":
            self.confirm_height()
        elif triggered == "apogee":
            self.record_apogee()
            if self.ascent_only:
                return True
        elif triggered:
            self.event(triggered, self.t, self.state)
            if triggered == "rail_exit":
                self.rail_exited = True
                # next_boundary coalesces knots within 1 ns. If rail exit is
                # just before burnout, latch the command at the later instant.
                if (self.chutes and self.chutes[0].mode in COMMAND_MODES
                        and self.t < self.motor.burnout_time <= min(self.t + 1e-9, self.end)
                        and not self.stop_at_rail_exit):
                    self.t = self.motor.burnout_time
            elif triggered == "recovery_trigger":
                self.recovery_peak = self.t
            elif triggered == "landing":
                self.landed = True
            elif triggered == "model_limit":
                self.out_of_range = True
            elif triggered == "terrain_limit":
                self.terrain_limit = True
                return True
        if self.t <= previous + 1e-12 and triggered is None:
            raise ProjectError("飞行积分未推进")
        return False

    def terminal_status(self):
        if self.terrain_limit:
            self.warnings.append("轨迹离开地形网格，未外推落点。")
            return FlightStatus.TERRAIN_LIMIT.value
        status = (
            "rail_exit"
            if self.stop_at_rail_exit and self.rail_exited
            else "apogee"
            if self.ascent_only and self.apogee is not None
            else "landed"
            if self.landed
            else "model_limit"
            if self.out_of_range
            else "truncated"
        )
        if self.failed_ascent or (
            not self.airborne and self.t >= self.motor.burnout_time and not self.stop_at_rail_exit
        ):
            status = FlightStatus.FAILED_ASCENT.value
            self.warnings.append("起飞失败，未建立离地上升段。")
        elif self.landed and not (
            self.diag.peak_height > 0
            and self.t > self.lift
            and (self.terrain or self.descending_start or self.apogee is not None and self.lift < self.apogee < self.t)
        ):
            self.landed = False
            status = FlightStatus.FAILED_ASCENT.value
            self.warnings.append("轨迹缺少有效上升与下降时序。")
        elif not self.rail_exited:
            status = "no_rail_exit"
            self.warnings.append("未离轨；该次轨迹不能作为正常自由飞行结果。")
        if status == "truncated":
            self.warnings.append("达到最大仿真时间，轨迹截断；尚未发生的事件不予推算。")
        if self.out_of_range:
            self.warnings.append("超过大气模型 20000 m 上限，停止积分。")
        return status

    def observations(self, observation_times):
        observed = {}
        if observation_times is not None:
            observation_times = np.asarray(observation_times, float)
            if observation_times.ndim != 1 or not np.isfinite(observation_times).all():
                raise ProjectError("观测时刻应为有限的一维数组")
            if not self.landed and np.any(observation_times > self.t + 1e-9):
                raise ProjectError("观测时刻超出积分终点")
            heights = np.zeros_like(observation_times)
            for begin, finish, dense, _ in self.segments:
                inside = (observation_times >= begin) & (observation_times <= finish)
                if inside.any():
                    z = dense(observation_times[inside])[2]
                    heights[inside] = z if self.terrain or self.rigid else np.maximum(0., z)
            for time, state in self.post_stage_states.items():
                heights[observation_times == time] = state[2]
            if self.post_release_state is not None:
                heights[observation_times == self.deployments["primary"]] = self.post_release_state[2]
            if self.rigid and self.landed:
                heights[observation_times >= self.t] = self.reported(self.state, True)['altitude_m']
            elif self.terrain and self.landed:
                heights[observation_times > self.t] = self.state[2]
            observed["observed_heights_m"] = heights.tolist()
        return observed

    def attached_time(self, time):
        # Until the event is latched the stage is still attached. This also
        # covers the last sample when the vehicle never leaves its support.
        if self.staged and time in self.motor.releases and time not in self.post_stage_states:
            return math.nextafter(time, -math.inf)
        return time

    def _descent_sampler(self):
        # bind() already excludes terrain, multiple stages and custom models.
        # An older compiled extension will use the ordinary sampler throughout.
        if (self.fast and not self.rigid and not self.separation_enabled
                and "primary" in self.deployments and self.physics == "standard"
                and self.p["body"]["drag_model"] == "constant"):
            return getattr(getattr(self.fast, "__self__", None), "descent_sample", None)
        return None

    def samples(self):
        samples = []
        if self.retain_samples:
            sample_times = np.unique(
                np.r_[
                    np.arange(0, self.t, self.q["output_step_s"]),
                    self.t,
                    [e["time_s"] for e in self.events],
                ]
            )
            descent_sample = self._descent_sampler()
            after = max(self.motor.duration, self.deployments["primary"]) if descent_sample else None
            template = None
            for ti, value, guided in sample_states(sample_times, self.segments, self.rail):
                deployed = descent_sample is not None and ti > after and not guided
                if deployed and template is not None:
                    row = descent_sample(float(ti), value, template)
                    if row is not None:
                        if self.landed and abs(ti - self.t) < 1e-8:
                            row["altitude_m"] = 0.0
                        samples.append(row)
                        continue
                # Dense segments end on the pre-impulse state. Use the right-hand
                # velocity here to match the already reduced mass of the carrier.
                if ti in self.post_stage_states:
                    value = self.post_stage_states[ti]
                if self.post_release_state is not None and ti == self.deployments["primary"]:
                    value = self.post_release_state
                if self.rigid and guided and len(value) == 13 and any(
                    e['event'] == 'rail_exit' and e['time_s'] == ti for e in self.events
                ):
                    value = value.copy()
                    value[12] = math.radians(self.p['rigid_body'].get('spin_deg_s', 0.))
                model_time = self.attached_time(float(ti))
                if self.rigid and self.fast and not guided:
                    d = self.fast(model_time, value, sample=True)
                else:
                    d = self.dynamics.evaluate(model_time, value, guided, True)
                estimate = d["coefficients"].drag
                stage = self.motor.index(model_time) if self.staged else None
                scale = self.dynamics.phases[stage].scale if self.staged else self.dynamics.scale
                # Preserve the legacy five-DOF sample format, including its component scaling.
                component_scale = scale if self.rigid else self.dynamics.scale
                mass = d["mass"]
                row = dict(
                    time_s=float(ti),
                    altitude_m=max(0.0, float(value[2])),
                    velocity_m_s=float(value[5]),
                    acceleration_m_s2=d["derivative"][5]
                    if self.lift is not None and ti >= self.lift
                    else 0.0,
                    mass_kg=mass.mass_kg,
                    cg_m=mass.cg_m,
                    inertia_kg_m2=mass.inertia_kg_m2,
                    thrust_n=d["thrust"],
                    drag_n=d["drag_vertical"],
                    dynamic_pressure_pa=d["q"],
                    mach=d["mach"],
                    density_kg_m3=d["air"].density,
                    pressure_pa=d["pressure"],
                    remaining_propellant_kg=d["remaining"],
                    cd_model=estimate.total,
                    cd_body=scale*d["coefficients"].axial,
                    reynolds=d["reynolds"],
                    east_m=float(value[0]),
                    north_m=float(value[1]),
                    speed_m_s=math.sqrt(sum(float(v) ** 2 for v in value[3:6])),
                    velocity_east_m_s=float(value[3]),
                    velocity_north_m_s=float(value[4]),
                    axis_east=d["axis"][0],
                    axis_north=d["axis"][1],
                    axis_up=d["axis"][2],
                    omega_east_rad_s=d["omega"][0],
                    omega_north_rad_s=d["omega"][1],
                    omega_up_rad_s=d["omega"][2],
                    alpha_deg=math.degrees(d["alpha"]),
                    recovery_cda_m2=d["cda"],
                    normal_force_n=d["normal_force_n"],
                    pitch_moment_nm=d["pitch_moment_nm"],
                    signed_axial=d["signed_axial"],
                    cn=d["cn"],
                )
                for name in (
                    "friction",
                    "nose_pressure",
                    "fin_pressure",
                    "base",
                    "body_friction",
                    "fin_friction",
                    "nose_wave",
                    "fin_leading",
                    "fin_trailing",
                    "fin_interference",
                    "launch_lug",
                    "transition_pressure",
                ):
                    row["cd_" + name] = component_scale * getattr(estimate, name, 0.0)
                if self.landed and abs(ti - self.t) < 1e-8:
                    row["altitude_m"] = 0.0
                if self.terrain or self.rigid:
                    row.update(self.reported(value, self.landed and ti == self.t))
                if self.rigid:
                    row.update(d["rigid"])
                if self.staged:
                    row["stage"] = 1+stage
                    row["cp_m"] = d["coefficients"].cp_m
                if deployed:
                    template = row
                samples.append(row)
        return samples

    def summary(self, late):
        speed = math.sqrt(sum(float(v) ** 2 for v in self.state[3:6])) if self.landed else None
        summary = dict(
            apogee_m=self.diag.peak_height,
            max_speed_m_s=self.diag.peak_speed,
            max_mach=self.diag.peak_mach,
            flight_time_s=self.t,
            landing_speed_m_s=speed,
            landing_vertical_speed_m_s=abs(float(self.state[5])) if self.landed else None,
            landing_energy_j=0.5 * self.dynamics.mass.at(self.t).mass_kg * speed**2
            if self.landed
            else None,
            rail_exit_speed_m_s=next(
                (e["speed_m_s"] for e in self.events if e["event"] == "rail_exit"), None
            ),
            deployment_altitude_m=next(
                (e["altitude_m"] for e in self.events if e["event"] == "deployment"), None
            ),
            main_deployment_altitude_m=next(
                (e["altitude_m"] for e in self.events if e["event"] == "main_deployment"), None
            ),
            opening_load_estimate_n=self.diag.opening_load,
            max_alpha_deg=math.degrees(self.diag.max_alpha)
            if self.diag.alpha_time is not None
            else None,
            max_alpha_time_s=self.diag.alpha_time,
            max_alpha_dynamic_pressure_pa=self.diag.alpha_q,
            max_dynamic_pressure_pa=self.diag.max_q,
            max_natural_frequency_rad_s=self.diag.max_frequency,
            frequency_adjacent_discontinuity=self.diag.frequency_adjacent_discontinuity,
            minimum_static_margin_cal=self.diag.minimum_margin,
            minimum_damping_ratio=self.diag.minimum_damping
            if math.isfinite(self.diag.minimum_damping)
            else None,
            max_rotation_step_period_fraction=self.diag.max_period_fraction,
        )
        summary.update(
            **self.diag.sm_points,
            phase_metrics=self.diag.phase_metrics,
            negative_margin_exposure_cal_pa_s=self.diag.exposure,
            free_minimum_static_margin_cal=self.diag.phase_metrics.get("free", {}).get(
                "minimum_static_margin_cal"
            ),
            alpha_over_10_duration_s=self.diag.over10,
            alpha_over_20_duration_s=self.diag.over20,
            alpha_over_5_duration_s=self.diag.alpha_duration,
            lateral_impulse_proxy_pa_s=self.diag.impulse_proxy,
            alpha_over_5_all_duration_s=self.diag.alpha_duration_all,
            lateral_impulse_proxy_all_pa_s=self.diag.impulse_proxy_all,
        )
        gravity = getattr(self.models.atmosphere, "gravity", lambda h: 9.80665)(
            self.launch["altitude_m"]
        )
        summary.update(
            late_deployments=late,
            apogee_time_s=self.apogee,
            max_alpha_all_deg=self.diag.max_alpha_all,
            liftoff_thrust_weight_ratio=(
                self.motor.at(self.lift)[0]
                * self.dynamics.tf
                / self.dynamics.mass.at(self.lift).mass_kg
                / gravity
                if self.lift is not None and gravity > 0
                else None
            ),
            launch_thrust_weight_ratio=(
                self.motor.total_impulse_ns
                / self.motor.burnout_time
                * self.dynamics.tf
                / self.start["mass"].mass_kg
                / gravity
                if gravity > 0
                and self.motor.burnout_time > 0
                and hasattr(self.motor, "total_impulse_ns")
                else None
            ),
        )
        summary.update(
            {
                key: self.diag.rail_diagnostics.get(key)
                for key in (
                    "rail_exit_alpha_deg",
                    "rail_exit_static_margin_cal",
                    "rail_exit_wind_speed_m_s",
                    "rail_exit_wind_speed_ratio",
                )
            }
        )
        for prefix in ("deployment", "main_deployment"):
            for suffix in ("speed_m_s", "airspeed_m_s", "flight_path_angle_deg", "time_s"):
                summary[prefix + "_" + suffix] = self.diag.deployment_diagnostics.get(
                    prefix + "_" + suffix
                )
        summary["deployment_apogee_offset_s"] = self.deployment_offset(summary["deployment_time_s"])
        if self.separation_enabled:
            summary.update(liftoff_time_s=self.lift, initial_mass_kg=self.start["mass"].mass_kg)
        if self.chutes and self.chutes[0].mode in COMMAND_MODES:
            detected = None if self.lift is None else self.lift + self.p["recovery"]["liftoff_delay_s"]
            summary.update(
                liftoff_detected_time_s=detected if detected is not None and detected <= self.t else None,
                recovery_confirmation_time_s=self.confirmation_time,
                recovery_confirmation_altitude_m=self.confirmation_altitude,
                recovery_filtered_height_m=self.sensor.reading if self.sensor else None,
                recovery_sample_count=self.sensor.count if self.sensor else 0,
                recovery_sample_noise_m=self.sensor.sigma if self.sensor else 0.0,
                recovery_trigger_time_s=self.command_times.get("primary"),
                recovery_trigger_altitude_m=self.trigger_altitude,
                recovery_trigger_reason=self.trigger_reason,
            )
            if self.sensor and self.sensor.inertial is not None:
                summary['recovery_inertial_skew_s'] = self.sensor.inertial.skew
                summary.update(('recovery_'+k, v) for k, v in self.sensor.accelerometer.diagnostics().items())
            if self.sensor and self.sensor.confirmed_at is not None:
                summary.update(recovery_threshold_m=self.sensor.decision_threshold,
                               recovery_compensation_m=self.sensor.decision_compensation,
                               recovery_pressure_error_m=self.sensor.decision_error,
                               recovery_elapsed_s=self.sensor.confirmed_at - self.sensor.detected)
        return summary

    def deployment_offset(self, deployed):
        if deployed is None or self.apogee is None:
            return None
        # A scheduled delay exactly on a strict threshold can gain an ulp when
        # two absolute times are subtracted. Only reuse the actual scheduled
        # interval when the primary chute fired at that exact timestamp.
        if not self.custom and not self.detect_peak:
            for chute in self.chutes:
                if (chute.name == "primary" and chute.mode == "apogee"
                        and deployed == self.apogee + chute.delay_s):
                    return chute.delay_s
        return abs(deployed - self.apogee)

    def result(self, status, observation_times):
        if (self.staged and self.lift is not None and not self.landed and not self.terrain_limit
                and not self.out_of_range and not self.failed_ascent):
            from .stages import stage_events
            stage_events(self)
        if self.t >= self.motor.burnout_time and not self.burnout_recorded and not (self.staged and self.lift is None):
            self.event("burnout", self.motor.burnout_time, self.state)
        self.events.sort(key=lambda e: e["time_s"])
        late = [
            chute.name
            for chute in self.chutes
            if self.landed
            and chute.name not in self.deployments
            and math.isfinite(self.due(chute))
            and self.due(chute) > self.t
        ]
        for name in late:
            self.warnings.append(("主伞" if name == "main" else "首伞") + "部署晚于落地")
        if self.landed:
            self.phases.append(dict(phase="landed", time_s=self.t))
        observed = self.observations(observation_times)
        samples = self.samples()
        if (
            self.diag.peak_mach > 2
            and getattr(self.models.aerodynamics, "mode", "constant") == "geometry"
        ):
            self.warnings.append("马赫数超过2，几何阻力关联式外推，未验证该速度范围。")
        if self.models.recovery.mode != "none" and not self.deployments and self.landed:
            if self.trigger_reason is None and self.confirmation_time is not None:
                self.warnings.append("定高已确认，落地时额外滤波延迟尚未结束，未发出开伞指令。")
            elif self.trigger_reason is None:
                self.warnings.append("落地前未满足开伞条件。")
            elif "primary" not in late:
                self.warnings.append("首伞已触发，落地时尚未部署。")
        stable = self.diag.minimum_margin > 0
        summary = self.summary(late)
        # Resolve both stages before checking any user-defined altitude limits.
        # The primary flight's events and trajectory remain section-specific.
        recovery = dict(summary=summary, warnings=self.warnings, **observed)
        if self.separation_enabled:
            from .separation import attach_payload

            attach_payload(self, recovery, observation_times)
        if self.terrain:
            summary['landing_ground_m'] = self.terrain.height(*self.state[:2]) if self.landed else None
        if self.rigid:
            summary['degrees_of_freedom'] = 6
            summary['launch_cg_height_m'] = self.launch_cg_height
        if self.staged:
            from .stages import attach_stages
            attach_stages(self, recovery, observation_times)
        if self.rigid:
            recovery['separation_checks'] = self.separation_checks
        from .validity import assess, messages
        from .risk import assess_flight

        risk = (
            None
            if self.env.get("archived_v2")
            else assess_flight(
                self.p,
                self.motor,
                self.env,
                summary,
                status,
                float(self.state[0]),
                float(self.state[1]),
                self.cancel,
                self.custom,
            )
        )
        assessment = assess(
            summary,
            status,
            self.p["attitude"]["mode"],
            self.out_of_range,
            project=self.p,
            environment=self.env,
            risk=risk,
        )
        self.warnings.extend(messages(assessment))
        if self.physics == "openrocket23":
            self.warnings.insert(
                0, "OpenRocket 23.09 实验性兼容模式。软件间的一致程度不能代表实飞精度。"
            )
        result = dict(
            **recovery,
            physics=self.physics,
            calc_path="compiled" if self.used_compiled else "python",
            solver_id="+".join(self.solvers) or "none",
            period_retries=self.period_retries,
            period_caps=self.period_caps,
            # Even without period caps, event restarts depend on the state.
            state_dependent="fixed-DOP853" in self.solvers,
            fixed_fallback=self.fixed_fallback,
            friction_nodes=self.friction_nodes,
            status=FlightStatus(status).value,
            valid_subsonic=bool(self.diag.peak_mach < 0.8 and not self.out_of_range),
            statically_stable=stable,
            drag_model=getattr(self.models.aerodynamics, "mode", "custom"),
            attitude_mode=self.p["attitude"]["mode"],
            assessment=assessment,
            samples=samples,
            events=self.events,
            phases=self.phases,
            nfev=self.nfev,
            east_m=float(self.state[0]) if self.landed else None,
            north_m=float(self.state[1]) if self.landed else None,
        )
        if self.sensor is not None and self.sensor.samples is not None:
            result["sensor_samples"] = self.sensor.samples
        if self.separation_enabled:
            from .recovery_metrics import attach_metrics

            attach_metrics(self.p, result)
        if self.staged:
            from .stages import check_recovery
            check_recovery(self.p, result)
            parts = [result, *result['boosters']]
            if 'upper' in result:
                parts.append(result['upper'])
            active = [part for part in parts if part['status'] != 'not_released']
            # The primary recovery hardware margins use its configured line
            # limits. Report the largest estimated opening load across rockets.
            loads = [summary['opening_load_estimate_n'] if self.deployments else None,
                     *(part.get('opening_load_estimate_n') for part in active[1:])]
            summary['max_opening_load_n'] = max((v for v in loads if v is not None), default=None)
            summary['max_drift_m'] = (max(math.hypot(part['east_m'], part['north_m']) for part in active)
                                      if all(part['status']=='landed' for part in active) else None)
        return result


class _Diagnostics:
    """All cumulative quantities belong to a single, accepted trajectory."""

    def __init__(self, p, dynamics, deployments, chutes, start, state):
        self.p, self.dynamics, self.deployments, self.chutes = p, dynamics, deployments, chutes
        self.rail_diagnostics = {}
        self.deployment_diagnostics = {}
        self.minimum_margin = (start["coefficients"].cp_m - start["mass"].cg_m) / p["body"]["diameter_m"]
        self.diameter = p["body"]["diameter_m"]
        self.phase_metrics = {}
        self.sm_points = {"burnout_static_margin_cal": None, "max_q_static_margin_cal": None}
        self.peak_height = max(0.0, float(state[2]))
        self.peak_speed = self.peak_mach = self.opening_load = self.max_alpha = 0.0
        self.alpha_time = self.alpha_q = None
        self.max_frequency = self.max_period_fraction = self.max_q = self.max_alpha_all = 0.0
        self.frequency_adjacent_discontinuity = False
        self.minimum_damping = math.inf
        self.alpha_duration = self.impulse_proxy = self.alpha_duration_all = self.impulse_proxy_all = 0.0
        self.over10 = self.over20 = self.exposure = 0.0

    def margin(self, d):
        return (d["coefficients"].cp_m - d["mass"].cg_m) / self.diameter

    def accept(self, t, sol, times, values, details, on_rail, rotational):
        span_name = "guide" if on_rail else "recovery" if self.deployments else "free"
        stats = self.phase_metrics.setdefault(
            span_name,
            dict(
                max_alpha_deg=None,
                minimum_static_margin_cal=None,
                max_dynamic_pressure_pa=0.0,
                duration_s=0.0,
            ),
        )
        stats["duration_s"] += float(times[-1] - times[0])
        if (rotational and t < self.dynamics.motor.burnout_time
                and (self.p.get("separation", {}).get("enabled") or self.p["recovery"]["mode"] in COMMAND_MODES)):
            from .preflight import record_boost_axis

            if 'rigid_body' in self.p:
                values = values.copy()
                values[6:9] = np.array([d['axis'] for d in details]).T
            record_boost_axis(stats, times, values, self.dynamics.motor.burnout_time)
        peak_q = max(details, key=lambda d: d["q"])
        if peak_q["q"] > self.max_q:
            self.max_q = peak_q["q"]
            self.sm_points["max_q_static_margin_cal"] = self.margin(peak_q)
        stats["max_dynamic_pressure_pa"] = max(stats["max_dynamic_pressure_pa"], peak_q["q"])
        angles = [d["alpha"] for d in details]
        pressures = [d["q"] for d in details]
        margins = [self.margin(d) for d in details]
        stats["minimum_static_margin_cal"] = min(
            min(margins),
            stats["minimum_static_margin_cal"]
            if stats["minimum_static_margin_cal"] is not None
            else math.inf,
        )
        active_angles = [
            math.degrees(d["alpha"])
            for d in details
            if d["speed"] > self.p["attitude"]["freeze_speed_m_s"]
        ]
        if active_angles:
            stats["max_alpha_deg"] = max(stats["max_alpha_deg"] or 0.0, max(active_angles))
        self.integrals(times, angles, pressures, margins, on_rail)
        self.max_alpha_all = max(self.max_alpha_all, max(active_angles, default=0.0))
        if not self.deployments:
            self.minimum_margin = min(self.minimum_margin, min(margins))
        if rotational:
            self.frequency_adjacent_discontinuity |= any(
                d.get("frequency_adjacent_discontinuity", False) for d in details
            )
            self.minimum_damping = min(
                self.minimum_damping,
                min(
                    (
                        d["damping_ratio"]
                        for d in details
                        if d["q"] > 1.0 and d["damping_ratio"] is not None
                    ),
                    default=math.inf,
                ),
            )
        self.peak_height = max(self.peak_height, float(np.max(values[2])))
        speeds = np.sqrt(np.sum(values[3:6] ** 2, axis=0))
        machs = np.array([d["mach"] for d in details])
        self.peak_speed = max(self.peak_speed, self.maximum(sol, times, speeds, on_rail, True))
        self.peak_mach = max(self.peak_mach, self.maximum(sol, times, machs, on_rail, False))
        self.opening(t, sol, times, details, on_rail)

    def integrals(self, times, angles, pressures, margins, on_rail):
        duration, impulse = exposure_integrals(times, angles, pressures)
        self.alpha_duration_all += duration
        self.impulse_proxy_all += impulse
        if not on_rail and not self.deployments:
            self.alpha_duration += duration
            self.impulse_proxy += impulse
            self.over10 += exposure_integrals(times, angles, pressures, math.radians(10.0))[0]
            self.over20 += exposure_integrals(times, angles, pressures, math.radians(20.0))[0]
            negative = np.maximum(0.0, -np.array(margins)) * pressures
            self.exposure += float(np.sum(np.diff(times) * (negative[:-1] + negative[1:]) * 0.5))

    def maximum(self, sol, times, metric, on_rail, speed):
        best = float(np.max(metric))
        j = int(np.argmax(metric))
        if 0 < j < len(times) - 1:

            def value_at(ti):
                value = sol.sol(ti)
                return (
                    math.sqrt(sum(float(v) ** 2 for v in value[3:6]))
                    if speed
                    else self.dynamics.evaluate(ti, value, on_rail, True)["mach"]
                )

            optimum = minimize_scalar(
                lambda ti: -value_at(ti),
                bounds=(times[j - 1], times[j + 1]),
                method="bounded",
                options={"xatol": 1e-10},
            )
            best = max(best, -float(optimum.fun))
        return best

    def opening(self, t, sol, times, details, on_rail):
        for ti, d in zip(times, details, strict=True):
            if (
                not on_rail
                and not (self.deployments and ti >= min(self.deployments.values()))
                and d["speed"] > self.p["attitude"]["freeze_speed_m_s"]
            ):
                if self.alpha_time is None or d["alpha"] > self.max_alpha:
                    self.max_alpha = d["alpha"]
                    self.alpha_time = float(ti)
                    self.alpha_q = d["q"]
        for chute in self.chutes:
            at = self.deployments.get(chute.name, math.inf)
            if t <= at + chute.inflation_time_s and float(sol.t[-1]) >= at:
                self.opening_load = max(
                    self.opening_load,
                    max(
                        (
                            chute.opening_coefficient * d["q"] * d["cda"]
                            for ti, d in zip(times, details, strict=True)
                            if at - 1e-9 <= ti <= at + chute.inflation_time_s + 1e-9
                        ),
                        default=0.0,
                    ),
                )
