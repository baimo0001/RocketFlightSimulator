"""Recovery separation impulse, fixed-wing payload and independently recovered upper stage."""
import math

import numpy as np
from scipy.integrate import solve_ivp

from .atmosphere import G0
from .project import ProjectError


def _heading(config):
    angle = math.radians(config['heading_deg'])
    return np.array([math.sin(angle), math.cos(angle), 0.])


def _direction(config, axis):
    if config['layout'] != 'side':
        return axis
    # Heading is an ENU bearing in both axis and quaternion modes.
    bearing = _heading(config)
    direction = bearing - np.dot(bearing, axis)*axis
    if np.linalg.norm(direction) < 1.e-10:
        direction = np.cross(axis, [0., 0., 1.])
    return direction/np.linalg.norm(direction)


def _canopy_exit(run, direction):
    """Kinematic diagnostic at the first deployment, before any recoil."""
    wind = run.models.wind.velocity(run.t, run.state[:3])
    flow = np.asarray(wind) - run.state[3:6]
    incoming = math.hypot(*flow)
    angle = None
    if incoming > 1.e-10:
        cosine = float(np.dot(direction, flow))/incoming
        angle = math.degrees(math.acos(min(1., max(-1., cosine))))
    speed = run.p['separation']['canopy_speed_m_s']
    airspeed = math.hypot(*(speed*direction - flow))
    altitude = min(20000., max(-500., run.launch['altitude_m'] + run.state[2]))
    density = run.models.atmosphere.at(altitude).density
    return dict(canopy_exit_direction_enu=direction.tolist(), canopy_exit_flow_angle_deg=angle,
                canopy_exit_airspeed_m_s=airspeed, canopy_exit_q_pa=.5*density*airspeed**2)


def release_payload(run):
    """Apply the relative launch velocity once, after latching primary deployment."""
    config = run.p['separation']
    axis = run.state[6:9]
    if run.rigid:
        from .rigid import basis
        axis = np.asarray(basis(run.state[6:10])[2])
    direction = _direction(config, axis)
    run.canopy_exit = _canopy_exit(run, direction)
    mass = run.dynamics.mass
    if not mass.removed:
        return
    loaded = mass.loaded.at(run.t).mass_kg
    relative = config['ejection_speed_m_s']*direction
    # With a glider, both body sections share the recoil velocity. Without
    # a glider, the measured relative speed applies to the upper section.
    run.shared_peak = (run.diag.peak_height, run.apogee)
    glider = 'payload' in mass.part_masses
    if run.rigid:
        from .section_model import split_state
        states, check = split_state(
            run.t, run.state, run.dynamics.body_at(run.t, before_recovery=True),
            run.dynamics.body_at(run.t), run.dynamics.rigid.removable,
            {'payload' if glider else 'upper': relative})
        run.separation_checks.append(check)
        run.state = states['primary']
        run.release_state = states.get('payload')
        run.upper_release_state = states.get('upper')
        run.diag.peak_height = max(run.diag.peak_height, float(run.state[2]))
    else:
        ejected = mass.part_masses['payload' if glider else 'upper']
        run.state[3:6] -= (ejected/loaded)*relative
        if glider:
            run.release_state = run.state.copy()
            run.release_state[3:6] += relative
        if config['layout'] == 'split':
            run.upper_release_state = run.state.copy()
            if not glider:
                run.upper_release_state[3:6] += relative
    run.event('separation', run.t, run.state)
    if run.state[5] <= 0. and run.apogee is None and not run.descending_start:
        # A downward jump across zero has no continuous root in the next segment.
        run.apogee, run.peak_z = run.t, float(run.state[2])
        run.event('apogee', run.t, run.state)


def _empty(mass):
    return dict(status='not_released', mass_kg=mass, release_time_s=None, apogee_m=None,
                apogee_time_s=None, landing_time_s=None, airtime_s=None, east_m=None,
                north_m=None, landing_speed_m_s=None, landing_vertical_speed_m_s=None,
                landing_energy_j=None, opening_load_estimate_n=None,
                solver_id='none', nfev=0, samples=[])


def _sample(time, state, mass, terrain=None):
    extra = terrain.fields(state) if terrain else {}
    altitude = extra.pop('altitude_m', max(0., float(state[2])))
    return dict(time_s=float(time), east_m=float(state[0]), north_m=float(state[1]),
                altitude_m=altitude, velocity_m_s=float(state[5]), **extra,
                velocity_east_m_s=float(state[3]), velocity_north_m_s=float(state[4]),
                speed_m_s=math.hypot(*state[3:6]), mass_kg=mass)


def _samples(sol, start, finish, peak, step, mass, terrain=None):
    nodes = np.arange(math.ceil(start/step), math.floor(finish/step)+1)*step
    times = np.unique(np.r_[nodes, start, finish, peak if peak is not None else start])
    times = times[(times >= start) & (times <= finish)]
    return [_sample(t, y, mass, terrain) for t, y in zip(times, sol.sol(times).T, strict=True)]


class _ChildFlight:
    def __init__(self, run, name, booster=None):
        self.run = run
        config = run.p['separation']
        self.upper = name == 'upper' or booster is not None
        if booster is None:
            self.mass = run.dynamics.mass.part_masses[name]
            self.initial = run.upper_release_state if self.upper else run.release_state
            self.start = run.deployments.get('primary')
            self.shared_peak = getattr(run, 'shared_peak', (0., None))
        else:
            self.mass, self.start, self.initial, peak, self.cda = booster
            self.shared_peak = (peak, None)
        self.wind = run.models.wind
        self.atmosphere = run.models.atmosphere
        self.gravity = getattr(self.atmosphere, 'gravity', lambda h: G0)
        self.altitude = run.launch['altitude_m']
        # The primary can turn around before the upper section. In ascent-only
        # runs stop that section at its own peak, never at the primary's peak.
        self.stop_at_peak = run.ascent_only and self.upper and self.initial is not None and self.initial[5] > 0
        self.end = run.t if run.ascent_only and not self.stop_at_peak else run.end
        if self.start is None:
            return
        if booster is not None:
            from .recovery import Chute
            r = run.p['recovery']
            self.chute = Chute(name, 'none', 0., 0., self.cda, 1., r['inflation_time_s'], r['opening_coefficient'])
        elif self.upper:
            self.chute = run.chutes[0]
            self.cda = config['split_area_m2']*config['split_cd']*run.env.get('parachute_factor', 1.)
        else:
            self.glide = _heading(config)*config['glide_m_s']
            self.sink = config['sink_m_s']

    def _drag_rate(self, t, z, vx, vy, vz):
        altitude = min(20000., max(-500., self.altitude+z))
        density = self.atmosphere.at(altitude).density
        area = self.cda*self.chute.fraction(t-self.start)
        return .5*density*area*math.hypot(vx, vy, vz)/self.mass

    def _rhs(self, t, y):
        u, v, w = self.wind.velocity(t, y[:3])
        x, n, z = y[3]-u, y[4]-v, y[5]-w
        g = self.gravity(self.altitude+y[2])
        if self.upper:
            rate = self._drag_rate(t, y[2], x, n, z)
        else:
            # First-order trim response with tau = sink/g. It carries the
            # release velocity continuously to the specified glide and sink.
            x -= self.glide[0]
            n -= self.glide[1]
            rate = g/self.sink
        return y[3], y[4], y[5], -rate*x, -rate*n, -rate*z-g

    def _opening_load(self, sol):
        end = min(sol.t[-1], self.start+self.chute.inflation_time_s)
        nodes = sol.t[sol.t <= end]
        times = np.unique(np.r_[nodes, (nodes[1:]+nodes[:-1])*.5, end])
        peak = 0.
        for t, y in zip(times, sol.sol(times).T, strict=True):
            x, n, z = y[3:] - self.wind.velocity(t, y[:3])
            rate = self._drag_rate(t, y[2], x, n, z)
            peak = max(peak, rate*self.mass*math.hypot(x, n, z))
        return float(peak*self.chute.opening_coefficient)

    def _solve(self):
        from .kernel import _LSODA_LOCK

        def landing(t, y):
            return self.run.terrain.clearance(t, y) if self.run.terrain else y[2]

        def peak(t, y):
            return y[5]

        def limit(t, y):
            return 20000.-self.altitude-y[2]

        landing.terminal = limit.terminal = True
        peak.terminal = self.stop_at_peak
        landing.direction = peak.direction = limit.direction = -1.
        events = [landing, peak, limit]
        if self.run.terrain:
            def edge(t, y):
                return self.run.terrain.edge(t, y)
            edge.terminal = True
            edge.direction = -1.
            events.append(edge)
        q = self.run.q
        step = q['max_step_s']
        if getattr(self.wind, 'gusts', ()):
            step = min(step, self.wind.step)
        self.run.check_cancel()
        # Child trim can be stiff. Keep the Fortran callback free of cancellation
        # exceptions and serialize it with LSODA calls in the main trajectory.
        with _LSODA_LOCK:
            sol = solve_ivp(self._rhs, (self.start, self.end), self.initial[:6],
                            method='LSODA', dense_output=self.upper or self.run.retain_samples or bool(self.run.terrain),
                            events=events,
                            max_step=step, rtol=min(q['rtol'], 1.e-7), atol=min(q['atol'], 1.e-9))
        self.run.check_cancel()
        if not sol.success:
            raise ProjectError('分离后轨迹未收敛：'+sol.message)
        if self.run.terrain:
            self.run.terrain.first_contact(sol, 0)
        return sol

    def result(self, flight, observation_times):
        out = _empty(self.mass)
        if self.initial is None:
            return out
        height, time = self.shared_peak
        if time is None and self.initial[5] <= 0.:
            time = 0. if self.run.descending_start else self.start
        out.update(status='truncated', release_time_s=self.start, apogee_m=height,
                   apogee_time_s=time)
        if self.end <= self.start:
            if self.run.retain_samples:
                out['samples'] = [_sample(self.start, self.initial, self.mass, self.run.terrain)]
            return out
        sol = self._solve()
        stop = float(sol.t[-1])
        final = sol.y[:, -1]
        for t, state in zip(sol.t_events[1], sol.y_events[1], strict=True):
            if state[2] > height:
                height, time = float(state[2]), float(t)
        if final[2] > height:
            height, time = float(final[2]), None
        out.update(apogee_m=height, apogee_time_s=time, solver_id='LSODA', nfev=sol.nfev)
        if sol.t_events[0].size:
            if self.run.terrain:
                out['landing_ground_m'] = float(final[2])
            speed = math.hypot(*final[3:6])
            out.update(status='landed', landing_time_s=stop, airtime_s=stop-self.start,
                       east_m=float(final[0]), north_m=float(final[1]), landing_speed_m_s=speed,
                       landing_vertical_speed_m_s=abs(float(final[5])),
                       landing_energy_j=.5*self.mass*speed**2)
        elif self.stop_at_peak and sol.t_events[1].size:
            out['status'] = 'apogee'
        elif sol.t_events[2].size:
            out['status'] = 'model_limit'
        elif self.run.terrain and sol.t_events[3].size:
            out['status'] = 'terrain_limit'
        if self.upper:
            out['opening_load_estimate_n'] = self._opening_load(sol)
            if height > flight['summary']['apogee_m'] and observation_times is not None:
                # Follow one physical trajectory after release. Taking pointwise
                # maxima could switch between sections during descent.
                times = np.asarray(observation_times, float)
                heights = np.asarray(flight['observed_heights_m'])
                inside = (times >= self.start) & (times <= stop)
                if inside.any():
                    z = sol.sol(times[inside])[2]
                    heights[inside] = z if self.run.terrain else np.maximum(0., z)
                if out['status'] == 'landed':
                    heights[times > stop] = final[2] if self.run.terrain else 0.
                elif np.any(times > stop + 1.e-9):
                    raise ProjectError('观测时刻超出独立上段积分终点')
                flight['observed_heights_m'] = heights.tolist()
        if self.run.retain_samples:
            out['samples'] = _samples(sol, self.start, stop, time, self.run.q['output_step_s'], self.mass, self.run.terrain)
        return out


def detached_booster(run, index, cfg, flight, observation_times):
    mass = cfg['dry_mass_kg']*run.env.get('mass_factor', 1.)
    if index not in run.dropped:
        return _empty(mass)
    from .section_flight import SectionFlight
    child = SectionFlight(run, 'booster', index)
    return child.result(flight, observation_times)


def attach_payload(run, result, observation_times=None):
    """Retain section data and report the peak of the highest rocket section."""
    summary = result['summary']
    if 'primary' in run.deployments:
        summary.update(run.canopy_exit)
    else:
        summary.update(canopy_exit_direction_enu=None, canopy_exit_flow_angle_deg=None,
                       canopy_exit_airspeed_m_s=None, canopy_exit_q_pa=None)
    for name in run.dynamics.mass.part_masses:
        # Inverse search uses rocket peaks, drift and loads only. Release and
        # recoil are already applied and the free glider cannot affect them.
        if name == 'payload' and run.env.get('skip_payload_trajectory'):
            continue
        if run.rigid and 'primary' in run.deployments:
            from .section_flight import SectionFlight
            trajectory = SectionFlight(run, name)
        else:
            trajectory = _ChildFlight(run, name)
        child = result[name] = trajectory.result(result, observation_times)
        for key in ('status', 'mass_kg', 'apogee_m', 'apogee_time_s', 'airtime_s', 'landing_time_s', 'east_m',
                    'north_m', 'landing_speed_m_s', 'landing_energy_j', 'opening_load_estimate_n'):
            summary[name+'_'+key] = child[key]
        if child['status'] in ('truncated', 'model_limit', 'terrain_limit') and not run.ascent_only:
            label = '独立上段' if name == 'upper' else '固定翼载荷'
            result['warnings'].append(label+'轨迹截断，未推算落点与完整留空时间。')
    if 'upper' in result:
        summary.update(primary_apogee_m=summary['apogee_m'],
                       primary_apogee_time_s=summary['apogee_time_s'])
        upper = result['upper']
        if upper['apogee_m'] is not None and upper['apogee_m'] > summary['apogee_m']:
            time = upper['apogee_time_s']
            if run.rigid or run.staged:
                summary['highest_section'] = 'upper'
            summary.update(apogee_m=upper['apogee_m'], apogee_time_s=time,
                           deployment_apogee_offset_s=None if time is None else abs(time-upper['release_time_s']))
