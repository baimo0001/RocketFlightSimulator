"""Causal height detection on accepted dense trajectories, independent of the output grid."""
from collections import deque
import math

import numpy as np
from scipy.optimize import brentq, minimize_scalar

from .accelerometer import Accelerometer
from .atmosphere import G0
from .project import ProjectError


class _InertialEstimate:
    """Integrate measured vertical acceleration only, from rest at liftoff."""

    def __init__(self, config, seed):
        self.weight = config['inertial_weight']
        self.lead = config['inertial_lead_s']
        self.height = self.velocity = 0.
        self.previous = None
        self.skew = config.get('inertial_skew_s', 0.)
        if seed is not None and config.get('inertial_skew_std_s'):
            # One residual channel offset per flight, independent of both noise streams.
            clock = np.random.default_rng([int(seed), 0x434C4B21])
            self.skew += clock.normal(0., config['inertial_skew_std_s'])
        if not math.isfinite(self.skew):
            raise ProjectError('惯性与气压时间差超出范围')
        self.history = deque()
        self.used_baro = self.used_prediction = None

    def _lagged(self, time, value):
        """Interpolate a past channel value. Do not fill the initial gap with a future frame."""
        self.history.append((time, value))
        at = time - abs(self.skew)
        tolerance = 8 * math.ulp(max(abs(time), 1.))
        while len(self.history) > 1 and self.history[1][0] <= at + tolerance:
            self.history.popleft()
        t0, v0 = self.history[0]
        if at < t0 - tolerance:
            return None
        if at <= t0 + tolerance or len(self.history) == 1:
            return v0
        t1, v1 = self.history[1]
        return v0 + (v1 - v0) * ((at - t0) / (t1 - t0))

    def update(self, time, acceleration, barometer):
        if self.previous is not None:
            t, a = self.previous
            dt = time - t
            dv = .5 * (a + acceleration) * dt
            self.height += (self.velocity + .5 * dv) * dt
            self.velocity += dv
        self.previous = time, acceleration
        estimate = self.height + self.lead * self.velocity
        # The common filter delay is handled by the flight kernel. Positive skew
        # means older IMU data, negative skew means older barometer data.
        if self.skew > 0.:
            estimate = self._lagged(time, estimate)
        elif self.skew < 0. and self.weight < 1.:
            barometer = self._lagged(time, barometer)
        self.used_baro, self.used_prediction = barometer, estimate
        if barometer is None or estimate is None:
            return None
        level = (1. - self.weight) * barometer + self.weight * estimate
        if not math.isfinite(level):
            raise ProjectError('惯性辅助读数溢出，请检查加速度与预测时间')
        return level


class HeightSensor:
    """One clock per flight. Never draw noise from an ODE or root callback."""

    def __init__(self, config, liftoff, threshold, environment, retain, *, dynamics=None):
        self.start = liftoff
        self.detected = liftoff + config.get('liftoff_delay_s', 0.)
        self.gain = config.get('time_gain_m_s', 0.)
        self.reference = config.get('time_reference_s', 0.)
        self.cp = config.get('static_pressure_cp', 0.) + environment.get('static_pressure_cp_offset', 0.)
        self.dynamics = dynamics
        self.probe = environment.get('probe_sensor', False)
        self.logging = dynamics is not None and config['mode'] == 'apogee'
        self.hz = config['sample_hz']
        probe_continuous = self.probe and not self.hz
        if probe_continuous:
            self.hz = 200.  # bracket only, never used for the continuous decision
        self.bias = config['sensor_bias_m'] + environment.get('sensor_bias_m', 0.)
        self.threshold = threshold
        self.window = deque(maxlen=1 if probe_continuous else int(config['average_samples']))
        self.total = 0.
        self.required = 1 if probe_continuous else int(config['confirm_samples'])
        self.count = self.streak = 0
        self.confirmed_at = self.reading = None
        self.decision_compensation = self.decision_threshold = self.decision_error = None
        self.samples = [] if self.hz and (retain or self.probe or environment.get('record_sensor')) else None
        # Preserve historical Sobol dimensions and make the noise stream independent of gusts.
        seed = environment.get('sensor_seed', environment.get('gust_seed'))
        self.inertial = self.accelerometer = None
        self.raw_log = self.logging and config.get('accel_errors_enabled', False) and any(config.get(k) for k in (
            'accel_scale_bias_pct', 'accel_scale_error_pct', 'accel_offset_mg', 'accel_offset_error_mg',
            'accel_cal_scale_pct', 'accel_cal_offset_mg'))
        if config.get('inertial_weight') and config['mode'] == 'ascent_altitude':
            if not config['sample_hz'] or dynamics is None:
                raise ProjectError('惯性辅助需要逐帧采样和加速度数据')
            self.inertial = _InertialEstimate(config, None if self.probe else seed)
        if self.inertial or self.raw_log:
            self._gravity = getattr(dynamics.models.atmosphere, 'gravity', lambda h: G0)
            self._site_altitude = dynamics.p['launch']['altitude_m']
            self.accelerometer = Accelerometer(config, None if self.probe else seed, self._gravity(self._site_altitude))
        self.sigma = config['sample_noise_m'] if seed is not None and self.hz and not self.probe else 0.
        self.rng = np.random.default_rng([int(seed), 0x53454E53]) if self.sigma else None

    def correction(self, time):
        return self.gain * (time - self.detected - self.reference)

    def _pressure(self, time, state, record=False, on_rail=False):
        """Use the actual air-relative speed, including all three wind components."""
        if self.dynamics is None or not (self.cp or record):
            return 0., None
        models = self.dynamics.models
        z = min(20000., max(-500., self.dynamics.p['launch']['altitude_m'] + float(state[2])))
        g = getattr(models.atmosphere, 'gravity', lambda h: G0)(z)
        wind = models.wind.velocity(time, state[:3])
        speed2 = sum((float(state[i+3])-wind[i])**2 for i in range(3))
        # Port pressure = ambient + Cp*q. Local hydrostatic linearization dh = -dp/(rho*g).
        error = -self.cp*speed2/(2*g)
        if not math.isfinite(error):
            raise ProjectError('静压误差超出可计算范围，请核对静压系数')
        if not record:
            return error, None
        air = models.atmosphere.at(z)
        q = .5 * air.density * speed2
        row = dict(airspeed_m_s=math.sqrt(speed2), dynamic_pressure_pa=q,
                   ambient_pressure_pa=air.pressure, port_pressure_pa=air.pressure+self.cp*q)
        if self.logging:
            # Translational acceleration at the CG, projected onto the simulated
            # axis after removing gravity. This is an ideal specific force.
            details = self.dynamics.evaluate(time, state, on_rail, True)
            ax, ay, az = details['derivative'][3:6]
            east, north, up = details['axis']
            row.update(vertical_acceleration_m_s2=az,
                       axial_specific_force_m_s2=ax*east + ay*north + (az+g)*up,
                       thrust_n=details['thrust'])
            if self.raw_log:
                row['raw_axial_specific_force_m_s2'] = self.accelerometer.raw(row['axial_specific_force_m_s2'])

        return error, row

    def _confirm(self, time, reading, error):
        self.confirmed_at, self.reading = time, reading
        self.decision_compensation = self.correction(time)
        self.decision_threshold = self.threshold + self.decision_compensation
        self.decision_error = error
        return time

    def _read(self, time, state, measurement, armed, on_rail):
        record = self.samples is not None and not self.probe
        error, extra = self._pressure(time, state, record, on_rail)
        measurement += error
        barometer = measurement
        if self.inertial is not None:
            # Virtual IMU after attitude projection and gravity removal. No true
            # position, speed, Cp or perturbation is passed to the estimator.
            az = self.dynamics.evaluate(time, state, on_rail)[5]
            gravity = self._gravity(self._site_altitude + float(state[2]))
            measured_acceleration = self.accelerometer.measure(az, gravity)
            measurement = self.inertial.update(time, measured_acceleration, barometer)
        if measurement is not None:
            if len(self.window) == self.window.maxlen:
                self.total -= self.window.popleft()
            self.window.append(measurement)
            self.total += measurement
        ready = measurement is not None and len(self.window) == self.window.maxlen
        filtered = self.total/len(self.window) if ready else None
        compensation = self.correction(time)
        level = self.threshold + compensation
        self.streak = self.streak+1 if armed and ready and filtered >= level else 0
        self.count += 1
        if self.samples is not None:
            row = dict(time_s=time, altitude_m=float(state[2]), measured_m=measurement,
                       filtered_m=filtered, armed=armed, consecutive=self.streak,
                       elapsed_s=time-self.detected, compensation_m=compensation,
                       threshold_m=level, pressure_error_m=error)
            if self.inertial is not None:
                row.update(barometric_m=barometer, inertial_height_m=self.inertial.height,
                           inertial_velocity_m_s=self.inertial.velocity,
                           imu_acceleration_m_s2=measured_acceleration,
                           imu_raw_specific_force_m_s2=self.accelerometer.raw(az+gravity),
                           imu_gravity_m_s2=gravity, **self.accelerometer.diagnostics(),
                           inertial_skew_s=self.inertial.skew,
                           fusion_barometric_m=self.inertial.used_baro,
                           fusion_inertial_m=self.inertial.used_prediction)
            if extra:
                row.update(extra)
            self.samples.append(row)
        if self.streak >= self.required and not (self.probe or self.logging):
            self._confirm(time, filtered, error)
            return True
        return False

    def _continuous(self, solution, unlock):
        """Locate the first upward crossing, including two roots within one solver step."""
        start, end = max(unlock, float(solution.t[0])), float(solution.t[-1])
        if start > end:
            return None

        def margin(t):
            state = solution.sol(t)
            error, _ = self._pressure(t, state)
            return float(state[2]) + self.bias + error - self.threshold - self.correction(t)

        times = solution.t[solution.t > start]
        times = np.r_[start, times]
        if self.cp:
            margins = np.array([margin(t) for t in times])
        else:
            margins = solution.sol(times)[2] + self.bias - self.threshold - self.correction(times)
        crossed = np.flatnonzero(margins >= 0.)
        if len(crossed):
            i = crossed[0]
            hit = start if i == 0 else brentq(margin, times[i-1], times[i], xtol=1.e-12)
        elif len(times) > 1:
            # The measured altitude minus the rising threshold may peak before
            # the physical apogee. Do not miss a brief positive maximum.
            i = int(np.argmax(margins))
            lo, hi = times[max(0, i-1)], times[min(len(times)-1, i+1)]
            top = minimize_scalar(lambda t: -margin(t), bounds=(lo, hi), method='bounded',
                                  options={'xatol': 1.e-11})
            if top.fun > 0.:
                return None
            hit = brentq(margin, lo, top.x, xtol=1.e-12)
        else:
            return None
        state = solution.sol(hit)
        if state[5] <= 1.e-8:
            return None
        error, _ = self._pressure(hit, state)
        return self._confirm(float(hit), float(state[2]) + self.bias + error, error)

    def scan(self, solution, unlock, *, on_rail=False):
        """Prime the average before unlock, then require consecutive qualified frames."""
        if self.gain or self.inertial is not None:
            unlock = max(unlock, self.detected)
        if not self.hz:
            return self._continuous(solution, unlock)
        end = float(solution.t[-1])
        tolerance = 8*math.ulp(max(1., abs(end)))
        last = math.floor((end-self.start+tolerance)*self.hz)
        while self.count <= last:
            stop = min(self.count+1024, last+1)
            times = self.start + np.arange(self.count, stop)/self.hz
            times = np.clip(times, solution.t[0], end)
            states = solution.sol(times)
            measured = states[2] + self.bias
            if self.rng is not None:
                measured += self.rng.normal(0., self.sigma, len(times))
            for t, state, value in zip(times, states.T, measured, strict=True):
                armed = bool(t >= unlock-tolerance and state[5] > 1.e-8)
                if self._read(float(t), state, float(value), armed, on_rail):
                    return self.confirmed_at
        return None


def clip_segment(solution, time):
    """Discard provisional un-deployed motion and roots after a confirmed frame."""
    i = np.searchsorted(solution.t, time, side='left')
    solution.t = np.r_[solution.t[:i], time]
    solution.y = np.column_stack((solution.y[:, :i], solution.sol(time)))
    solution.t_events = [[] for _ in solution.t_events]
    if hasattr(solution, 'friction_nodes_s'):
        solution.friction_nodes_s = tuple(t for t in solution.friction_nodes_s if t <= time)
