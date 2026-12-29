"""Integrate each released section with its own motor, recovery and terminal events."""
import math
from contextlib import nullcontext

import numpy as np
from scipy.integrate import solve_ivp

from .project import ProjectError
from .recovery import Chute
from .rigid import normalized
from .section_loads import SectionLoads
from .separation import _empty, _sample


class SectionFlight:
    def __init__(self, run, name, index=None):
        self.run, self.name = run, name
        self.loads = SectionLoads(run, name, index)
        self.fast = None
        if run.rigid and run.fast is not None:
            from ._rigid import SectionPoint
            self.fast = SectionPoint(self.loads).point
        r = run.p['recovery']
        cfg = self.loads.stage or {}
        self.trigger = cfg.get('recovery_trigger', 'none' if name == 'payload' else 'separation')
        self.delay = cfg.get('recovery_delay_s', 0.)
        self.burnout = self.loads.burnout
        if index is not None:
            self.start, initial = run.dropped[index]
            area = cfg['recovery_cda_m2']
        else:
            self.start = run.deployments['primary']
            initial = run.upper_release_state if name == 'upper' else run.release_state
            sep = run.p['separation']
            area = sep['split_area_m2']*sep['split_cd'] if name == 'upper' else 0.
        self.chute = Chute(name, self.trigger, self.delay, 0., area*run.env.get('parachute_factor', 1.),
                           1., cfg.get('recovery_inflation_s', r['inflation_time_s']), r['opening_coefficient'])
        self.initial = initial.copy() if run.rigid else initial[:6].copy()
        # split_state balances the bodies in the carrier's ignition-CG frame.
        # Translate only this independent copy, once, before any contact test,
        # force evaluation, peak measurement or dense-output interpolation.
        self.launch_cg_height = run.launch_cg_height
        self.initial[2] += self.launch_cg_height
        self.t, self.state = self.start, self.initial.copy()
        self.segments, self.events = [], []
        self.nfev, self.opening = 0, None
        self.status = 'truncated'
        self.deploy = math.inf
        # A downward separation impulse need not be the final turn. A live
        # motor can reverse it. Retain local maxima but arm recovery only
        # once thrust has ended and we know which way this body is moving.
        self.powered_end = max(self.start, self.burnout or self.start)
        self.last_turn = self.start
        # A release exactly at apogee can inherit a positive root residual
        # smaller than the velocity tolerance of the dense interpolator.
        descending = self.state[5] <= 1.e-10
        self.found_peak = descending and self.powered_end == self.start
        # The pre-release CG belongs to the carrier. A low aft section may
        # never reach that height even when it continues to climb on its own.
        self.height = float(self.state[2])
        self.peak = self.start if descending else None
        if self.trigger == 'separation' or (self.trigger == 'apogee' and self.found_peak):
            self.schedule(self.t)
        self.knots = []
        if self.burnout is not None and self.burnout > self.start:
            self.knots = [self.loads.ignition+float(t) for t in self.loads.motor.time
                          if self.start < self.loads.ignition+float(t) < self.burnout]+[self.burnout]

    def schedule(self, t):
        self.deploy = max(t+self.delay, self.burnout or 0.)

    def cda(self, t):
        return self.chute.area_m2*self.chute.fraction(t-self.deploy)

    def reported(self, t, y, mass):
        # Integration, atmosphere, wind and contact remain in pad coordinates.
        row = _sample(t, y, mass, self.run.terrain)
        if self.run.rigid:
            ground = row.get('ground_m', 0.) - self.launch_cg_height
            altitude = float(y[2]) - self.launch_cg_height
            if self.status == 'landed' and t == self.t:
                altitude = ground
            row.update(altitude_m=altitude, ground_m=ground, agl_m=max(0., altitude-ground))
        return row

    def event(self, name, t, y):
        info = self.reported(t, y, self.loads.properties(t)[0].mass)
        self.events.append(dict(event=name, **info))

    def integrate(self, target):
        from .kernel import _LSODA_LOCK
        run, q = self.run, self.run.q
        terrain = run.terrain

        def landing(t, y):
            return terrain.clearance(t, y) if terrain else y[2]

        def limit(t, y):
            return 20000.-self.loads.altitude-y[2]

        def edge(t, y):
            return terrain.edge(t, y)

        def peak(t, y):
            return y[5]

        events = [landing, limit]
        if terrain:
            events.append(edge)
        if not self.found_peak:
            events.append(peak)
        for event in events:
            event.direction, event.terminal = -1., True
        powered = self.t < self.powered_end
        peak.terminal = not powered
        active = self.t >= self.deploy

        evaluate = self.fast or self.loads.evaluate

        def rhs(t, y):
            return evaluate(t, y, self.cda(t) if active else 0.)

        step = q['max_step_s']
        if getattr(self.loads.wind, 'gusts', ()):
            step = min(step, self.loads.wind.step)
        run.check_cancel()
        with _LSODA_LOCK if q['method'] == 'LSODA' else nullcontext():
            sol = solve_ivp(rhs, (self.t, target), self.state, method=q['method'],
                            dense_output=True, events=events, max_step=step,
                            rtol=min(q['rtol'], 1.e-7), atol=min(q['atol'], 1.e-9))
        run.check_cancel()
        if not sol.success or not np.all(np.isfinite(sol.y[:, -1])):
            raise ProjectError('分离体积分未收敛。'+sol.message)
        if terrain:
            terrain.first_contact(sol, 0)
        self.nfev += sol.nfev
        self.segments.append(sol)
        self.t = float(sol.t[-1])
        self.state = sol.y[:, -1].copy()
        if run.rigid:
            self.state[6:10] = normalized(self.state[6:10])
        if active and sol.t[0] <= self.deploy+self.chute.inflation_time_s:
            self.opening_load(sol)
        self.record_turns(sol, events, peak)
        hit = next((f for f, ts in zip(events, sol.t_events, strict=True)
                    if f.terminal and len(ts)), None)
        if hit is not None and hit is not peak:
            self.status = {landing: 'landed', limit: 'model_limit', edge: 'terrain_limit'}[hit]
        elif hit is peak or (powered and self.t == self.powered_end and self.state[5] <= 0.):
            self.found_peak = True
            if self.trigger == 'apogee':
                self.schedule(self.last_turn)
            if run.ascent_only:
                self.status = 'apogee'
        if self.state[2] > self.height and self.t != self.peak:
            self.height, self.peak = float(self.state[2]), None
            self.events = [e for e in self.events if e['event'] != 'apogee']

    def record_turns(self, sol, events, peak):
        if peak not in events:
            return
        i = events.index(peak)
        for t, state in zip(sol.t_events[i], sol.y_events[i], strict=True):
            self.last_turn = float(t)
            if state[2] >= self.height:
                self.height, self.peak = float(state[2]), float(t)
                self.events = [e for e in self.events if e['event'] != 'apogee']
                self.event('apogee', self.peak, state)

    def opening_load(self, sol):
        stop = min(self.deploy+self.chute.inflation_time_s, self.t)
        nodes = sol.t[sol.t <= stop]
        times = np.unique(np.r_[nodes, .5*(nodes[1:]+nodes[:-1]), stop])
        for t, y in zip(times, sol.sol(times).T, strict=True):
            load = self.loads.evaluate(t, y, self.cda(t), True)['chute_force_n']
            self.opening = max(self.opening or 0., float(load)*self.chute.opening_coefficient)

    def solve(self):
        terrain = self.run.terrain
        if terrain and terrain.edge(self.t, self.state) < 0.:
            self.status = 'terrain_limit'
        elif (terrain.clearance(self.t, self.state) if terrain else self.state[2]) <= 0.:
            self.status = 'landed'
            self.state[2] = terrain.height(*self.state[:2]) if terrain else 0.
            self.initial[2] = self.state[2]
            self.height, self.peak = float(self.state[2]), self.start
        elif self.state[2]+self.loads.altitude >= 20000.:
            self.status = 'model_limit'
        elif self.run.ascent_only and self.found_peak:
            self.status = 'apogee'
        if self.status in ('landed', 'terrain_limit', 'model_limit'):
            self.deploy = math.inf
        while True:
            if self.t == self.burnout and self.t > self.start:
                self.event('burnout', self.t, self.state)
            if self.t == self.deploy:
                self.event('deployment', self.t, self.state)
            if self.status != 'truncated' or self.t >= self.run.end:
                break
            targets = [self.run.end, self.deploy, self.deploy+self.chute.inflation_time_s, *self.knots]
            self.integrate(min(t for t in targets if t > self.t))
        if self.status in ('landed', 'terrain_limit', 'model_limit'):
            self.event('landing' if self.status == 'landed' else self.status, self.t, self.state)

    def states(self, times):
        values = np.broadcast_to(self.initial, (len(times), len(self.initial))).copy()
        for sol in self.segments:
            inside = (times >= sol.t[0]) & (times <= sol.t[-1])
            if inside.any():
                values[inside] = sol.sol(times[inside]).T
        return values

    def samples(self):
        step = self.run.q['output_step_s']
        nodes = np.arange(math.ceil(self.start/step), math.floor(self.t/step)+1)*step
        extra = [e['time_s'] for e in self.events]+self.knots
        times = np.unique(np.r_[nodes, self.start, self.t, extra, self.deploy+self.chute.inflation_time_s])
        times = times[(times >= self.start) & (times <= self.t)]
        rows = []
        for t, y in zip(times, self.states(times), strict=True):
            data = self.loads.evaluate(t, y, self.cda(t), True)
            row = self.reported(t, y, data['mass_kg'])
            row.update(data)
            rows.append(row)
        return rows

    def observe(self, flight, observation_times):
        # A simulated altimeter is zeroed at ignition, even when its section
        # reaches a higher peak. Do not splice pad heights into that series.
        if (self.name == 'payload' or observation_times is None or
                self.height - self.launch_cg_height <= flight['summary']['apogee_m']):
            return
        times = np.asarray(observation_times, float)
        heights = np.asarray(flight['observed_heights_m'], float)
        inside = (times >= self.start) & (times <= self.t)
        heights[inside] = self.states(times[inside])[:, 2] - self.launch_cg_height
        if self.status == 'landed':
            heights[times > self.t] = (self.state[2] if self.run.terrain else 0.) - self.launch_cg_height
        elif np.any(times > self.t+1.e-9):
            raise ProjectError('观测时刻超出分离体积分终点。')
        flight['observed_heights_m'] = heights.tolist()

    def result(self, flight, observation_times):
        self.solve()
        y, stop = self.state, self.t
        mass = self.loads.properties(stop)[0].mass
        out = _empty(mass)
        out.update(status=self.status, end_time_s=stop, release_time_s=self.start,
                   release_mass_kg=self.loads.properties(self.start)[0].mass,
                   apogee_m=self.height - self.launch_cg_height, apogee_time_s=self.peak,
                   solver_id=self.run.q['method'] if self.nfev else 'none', nfev=self.nfev,
                   degrees_of_freedom=6 if self.run.rigid else 3, events=self.events,
                   deployment_time_s=self.deploy if self.deploy <= stop else None,
                   burnout_time_s=self.burnout if self.burnout and self.start < self.burnout <= stop else None,
                   opening_load_estimate_n=self.opening)
        if self.run.rigid:
            out['launch_cg_height_m'] = self.launch_cg_height
            out['calc_path'] = 'compiled' if self.fast and self.nfev else 'python'
        if self.status == 'landed':
            speed = math.hypot(*y[3:6])
            if stop == self.start:
                out['contact_at_release'] = True
            out.update(landing_time_s=stop, airtime_s=stop-self.start,
                       east_m=float(y[0]), north_m=float(y[1]), landing_speed_m_s=speed,
                       landing_vertical_speed_m_s=abs(float(y[5])), landing_energy_j=.5*mass*speed**2)
            if self.run.terrain:
                out['landing_ground_m'] = float(self.run.terrain.height(*y[:2]))
        if self.run.retain_samples:
            out['samples'] = self.samples()
        self.observe(flight, observation_times)
        return out
