"""Serial rigid stages, with independent motion after the release boundary."""
import bisect
import math
from dataclasses import replace

import numpy as np

from .mass import MassModel, MassState
from .project import ProjectError
from .section_model import Body, cylinder, section_config, split_state

THRUST_FIELDS = ('thrust_tilt_east_deg', 'thrust_tilt_north_deg',
                 'thrust_offset_east_m', 'thrust_offset_north_m')
REQUIRED = {'dry_mass_kg', 'propellant_mass_kg', 'length_m', 'curve',
            'separation_delay_s', 'ignition_delay_s', 'recovery_cda_m2'}
OPTIONAL = {'dry_cg_m', 'propellant_cg_m', 'separation_speed_m_s', 'separation_time_s',
            'recovery_trigger', 'recovery_delay_s', 'recovery_inflation_s', 'drag_scale',
            'detached', *THRUST_FIELDS}


def _burnout(points, label):
    if (not isinstance(points, list) or len(points) < 3
            or any(not isinstance(row, (tuple, list)) or len(row) != 2 or
                   any(type(v) not in (int, float) or not math.isfinite(v) or v < 0
                       for v in row) for row in points)
            or points[0][0] or points[0][1] or points[-1][1]
            or not any(f > 0. for _, f in points)
            or any(a[0] >= b[0] for a, b in zip(points, points[1:], strict=False))):
        raise ProjectError(label+'推力曲线须从零秒起，时间递增、推力非负、首尾为零且总冲为正。')
    return points[max(j for j, (_, f) in enumerate(points) if f > 0.)+1][0]


def validate_boosters(stages, project=None):
    if not isinstance(stages, list) or not 1 <= len(stages) <= 12:
        raise ProjectError('请按点火顺序填写 1～12 个附加动力级，末级使用工程原发动机。')
    for i, cfg in enumerate(stages, 1):
        label = f'第 {i} 级'
        if not isinstance(cfg, dict) or REQUIRED-set(cfg) or set(cfg)-REQUIRED-OPTIONAL:
            raise ProjectError(label+'字段不完整或有未知项。')
        burnout = _burnout(cfg['curve'], label)
        trigger = cfg.get('recovery_trigger', 'separation')
        if trigger not in ('none', 'apogee', 'separation'):
            raise ProjectError(label+'回收触发方式无效。')
        for key in set(cfg)-{'curve', 'recovery_trigger', 'detached'}:
            v = cfg[key]
            if type(v) not in (float, int) or not math.isfinite(v) or (key not in THRUST_FIELDS and v < 0):
                raise ProjectError(f'{label} {key} 需要有效有限数值。')
            if (key in ('dry_mass_kg', 'propellant_mass_kg', 'length_m', 'drag_scale')
                    or (key == 'recovery_cda_m2' and trigger != 'none')) and v <= 0:
                raise ProjectError(f'{label} {key} 必须大于零。')
        if max(cfg.get('dry_cg_m', 0.), cfg.get('propellant_cg_m', 0.)) > cfg['length_m']:
            raise ProjectError(label+'重心必须位于本级内部。')
        if cfg.get('drag_scale', 1.) > 100.:
            raise ProjectError(label+'阻力倍率超出范围。')
        if 'separation_time_s' in cfg:
            if project is not None and 'rigid_body' not in project:
                raise ProjectError(label+'提前分离须启用六自由度。')
            if cfg['separation_delay_s'] or not 0. < cfg['separation_time_s'] < burnout:
                raise ProjectError(label+'提前分离必须在本级点火与燃尽之间，且燃尽后分离延迟须为零。')
        if project is not None:
            section_config(project, 'booster', cfg)
            for key in THRUST_FIELDS:
                if abs(cfg.get(key, 0.)) > (10. if key.endswith('_deg') else project['body']['diameter_m']/2):
                    raise ProjectError(f'{label} {key} 超出推力偏差允许范围。')


def stage_attitude(project, cfg):
    return dict(project['attitude'], **{key: cfg[key] for key in THRUST_FIELDS if key in cfg})


def booster_properties(cfg, fuel, diameter, factor=1.):
    """CG relative to the detached stage nose, including any unspent fuel."""
    dry = cfg['dry_mass_kg']
    length = cfg['length_m']
    x, y = cfg.get('dry_cg_m', length/2.), cfg.get('propellant_cg_m', length/2.)
    m = dry+fuel
    cg = (dry*x+fuel*y)/m
    i, _, k = cylinder(m, length, diameter/2.)
    i += dry*fuel/m*(x-y)**2
    return Body(m*factor, cg, (i*factor, i*factor, k*factor))


class Stack:
    """Right-continuous histories of the still-attached vehicle only."""
    def __init__(self, p, final, stretch=1.):
        from .motor import build_motor
        from .burn_duration import apply_burn_duration
        self.config = p['boosters']
        self.starts, self.stops, self.releases = [0.], [], []
        self.motors, self.noses = [], []
        self.warnings = list(final.warnings)
        self.diameter = p['body']['diameter_m']
        self.length = end = p['body']['length_m']+sum(s['length_m'] for s in self.config)
        for number, s in enumerate(self.config, 1):
            base = {k: v for k, v in p.items() if k not in ('boosters', 'terrain', 'rigid_body', 'variants')}
            base['motor'] = dict(p['motor'], mode='curve', curve=s['curve'],
                                 propellant_mass_kg=s['propellant_mass_kg'])
            m, _ = apply_burn_duration(build_motor(base), {'burn_time_factor': stretch})
            self.motors.append(m)
            end -= s['length_m']
            self.noses.append(end)
            self.stops.append(self.starts[-1]+m.burnout_time)
            release = (self.starts[-1]+s['separation_time_s'] if 'separation_time_s' in s
                       else self.stops[-1]+s['separation_delay_s'])
            if release-self.starts[-1] <= 1.e-9 or not math.isfinite(release+s['ignition_delay_s']):
                raise ProjectError(f'第 {number} 级时间不可分辨或超出数值范围。')
            self.releases.append(release)
            self.starts.append(release+s['ignition_delay_s'])
        self.motors.append(final)
        self.burnout_time = self.starts[-1]+final.burnout_time
        self.stops.append(self.burnout_time)
        self.duration = self.starts[-1]+final.duration
        self.total_impulse_ns = sum(m.total_impulse_ns for m in self.motors)
        self.effective_burn_time = sum(m.effective_burn_time for m in self.motors)
        self.propellant_mass_kg = sum(m.propellant_mass_kg for m in self.motors)
        self.isp_s = self.total_impulse_ns/(9.80665*self.propellant_mass_kg)
        # Preserve the force just before early detachment in plots, without
        # introducing a sub-nanosecond artificial step in the ODE.
        knots = [start+float(t) for i, (start, m) in enumerate(zip(self.starts, self.motors, strict=True))
                 for t in m.time if m is final or start+float(t) <= min(self.stops[i], self.releases[i])]
        self.boundaries = sorted(set(knots+self.releases+self.starts+[self.burnout_time]))
        left = [math.nextafter(t, -math.inf) for i, t in enumerate(self.releases) if t < self.stops[i]]
        self.time = np.unique(self.boundaries+left)
        table = [self.at(t) for t in self.time]
        self.thrust = np.array([r[0] for r in table])
        self.remaining = np.array([r[1] for r in table])
        self.pressure = None if final.pressure is None else np.array([r[2] or 0. for r in table])

    def index(self, t):
        return bisect.bisect_right(self.releases, t)

    def at(self, t):
        i = self.index(t)
        force, remaining, pressure = self.motors[i].at(t-self.starts[i])
        if t >= self.stops[i] and self.motors[i].mode == 'curve_proportional':
            # Subtracting a delayed ignition can place a burnout one ulp early.
            force, remaining = 0., 0.
        return force, remaining+sum(m.propellant_mass_kg for m in self.motors[i+1:]), pressure

    def component(self, i, t):
        m = self.motors[i]
        thrust, fuel, _ = m.at(t-self.starts[i])
        part = booster_properties(self.config[i], fuel, self.diameter)
        return part.mass, self.noses[i]+part.cg, part.inertia[0], thrust*m.propellant_mass_kg/m.total_impulse_ns

    def components(self, t):
        for i in range(self.index(t), len(self.config)):
            yield self.component(i, t)

    def roll_components(self, t, diameter):
        i = self.index(t)
        fuel = self.motors[-1].at(t-self.starts[-1])[1]
        extra = sum(self.config[j]['dry_mass_kg']+self.motors[j].at(t-self.starts[j])[1]
                    for j in range(i, len(self.config)))
        return fuel, extra*(diameter/2)**2

    def geometry(self, p, i):
        if i == len(self.config):
            return p
        extra = sum(s['length_m'] for s in self.config[i:])
        b, cfg = p['body'], self.config[i]
        length = b['length_m']+extra
        return dict(p, body=dict(b, length_m=length, fin_position_m=b['fin_position_m']+extra,
                                 drag_scale=cfg.get('drag_scale', b['drag_scale'])),
                    motor=dict(p['motor'], nozzle_position_m=length),
                    attitude=stage_attitude(p, cfg))


class StackedMass:
    def __init__(self, project, stack, env):
        self.stack = stack
        self.mass = MassModel(project, stack.motors[-1])
        self.factor = env.get('mass_factor', 1.)
        self.shift = env.get('cg_shift_m', 0.)

    def at(self, t):
        mass, cg, inertia, flow = self.mass.at(t-self.stack.starts[-1])
        for m, center, intrinsic, rate in self.stack.components(t):
            inertia += intrinsic+mass*m/(m+mass)*(center-cg)**2
            cg = (mass*cg+m*center)/(mass+m)
            mass += m
            flow += rate
        length = self.mass.length+sum(s['length_m'] for s in self.stack.config[self.stack.index(t):])
        if not 0. <= cg+self.shift <= length:
            raise ProjectError('分级后的重心超出当前箭体。')
        return MassState(mass*self.factor, cg+self.shift, inertia*self.factor, flow*self.factor)


class StagedDynamics:
    def __init__(self, p, stack, env, models, rail, deployments):
        from .aerodynamics import Aerodynamics
        from .dynamics import FlightDynamics
        self.p, self.motor, self.models = p, stack, models
        self.phases = []
        mass = StackedMass(p, stack, env)
        for i in range(len(stack.motors)):
            stage = stack.geometry(p, i)
            stage_models = replace(models, mass=mass, aerodynamics=Aerodynamics(stage))
            self.phases.append(FlightDynamics(stage, stack, env, stage_models, rail, deployments))
        self.mass, self.tf, self.scale = self.phases[-1].mass, self.phases[-1].tf, self.phases[-1].scale
        self.rigid = self.phases[-1].rigid

    def body_at(self, t, before_recovery=False):
        return self.phases[self.motor.index(t)].body_at(t, before_recovery)

    def evaluate(self, t, state, on_rail=False, details=False):
        return self.phases[self.motor.index(t)].evaluate(t, state, on_rail, details)


def _drop(run, i):
    stack, t = run.motor, run.t
    cfg = stack.config[i]
    speed = cfg.get('separation_speed_m_s', 0.)
    if not run.rail_exited or run.state[5] <= 0:
        raise ProjectError('分级时尚未离轨或已停止上升，串联动力模型不适用于此工况。')
    if run.rigid:
        from .rigid import basis
        parent = run.dynamics.body_at(math.nextafter(t, -math.inf))
        retained = run.dynamics.body_at(t)
        fuel = stack.motors[i].at(t-stack.starts[i])[1]
        part = booster_properties(cfg, fuel, stack.diameter, run.env.get('mass_factor', 1.))
        part = replace(part, cg=stack.noses[i]+part.cg+run.env.get('cg_shift_m', 0.))
        name = f'booster_{i+1}'
        relative = -speed*np.asarray(basis(run.state[6:10])[2])
        split, check = split_state(t, run.state, parent, retained, {name:part}, {name:relative})
        run.separation_checks.append(check)
        run.state, detached = split['primary'], split[name]
        run.diag.peak_height = max(run.diag.peak_height, float(run.state[2]))
    else:
        # Preserve the legacy coincident-CG convention when rotation is disabled.
        child_mass = cfg['dry_mass_kg']*run.env.get('mass_factor', 1.)
        total = run.dynamics.mass.at(t).mass_kg+child_mass
        relative = -speed*run.state[6:9]
        run.state[3:6] -= child_mass/total*relative
        detached = run.state.copy()
        detached[3:6] += relative
    run.dropped[i] = (t, detached)
    run.event(f'stage_{i+1}_separation', t, run.state)
    ended = run.check_handoff()
    run.post_stage_states[t] = run.state.copy()
    return ended


def stage_events(run):
    """Only latch reached boundaries. A released live motor burns out on its own track."""
    stack = run.motor
    for i, drop in enumerate(stack.releases):
        if i not in run.dropped:
            if i not in run.spent and run.t >= stack.stops[i] and stack.stops[i] <= drop:
                run.event(f'stage_{i+1}_burnout', run.t, run.state)
                run.spent.add(i)
            if run.t >= drop:
                if _drop(run, i):
                    return
            else:
                break
        if i not in run.ignited and run.t >= stack.starts[i+1]:
            run.event(f'stage_{i+2}_ignition', run.t, run.state)
            run.ignited.add(i)


def impulse_until(motor, elapsed):
    """Exact integral of the same piecewise linear thrust used by Motor.at."""
    if elapsed <= 0:
        return 0.
    if elapsed >= motor.burnout_time:
        return motor.total_impulse_ns
    n = bisect.bisect_left(motor.time, elapsed)
    times = np.r_[motor.time[:n], elapsed]
    forces = np.r_[motor.thrust[:n], motor.at(elapsed)[0]]
    return float(np.trapz(forces, times))


def stage_history(run, children):
    stack = run.motor
    history = []
    for i, m in enumerate(stack.motors):
        child = children[i] if i < len(children) else None
        ignited = i == 0 or i-1 in run.ignited
        released = i in run.dropped
        release = stack.releases[i] if released else None
        finish = child['end_time_s'] if released else run.t
        elapsed = max(0., finish-stack.starts[i]) if ignited else 0.
        burned = ignited and stack.stops[i] <= finish
        attached_until = min(elapsed, release-stack.starts[i]) if released else elapsed
        thrust_scale = run.dynamics.tf
        total = impulse_until(m, elapsed)*thrust_scale
        retained = impulse_until(m, attached_until)*thrust_scale
        history.append(dict(
            stage=i+1, ignition_time_s=stack.starts[i] if ignited else None,
            burnout_time_s=stack.stops[i] if burned else None, separation_time_s=release,
            total_impulse_ns=m.total_impulse_ns*thrust_scale, delivered_impulse_ns=total,
            attached_impulse_ns=retained, detached_impulse_ns=total-retained,
            propellant_mass_kg=m.propellant_mass_kg*run.env.get('mass_factor', 1.),
            separation_mass_kg=child['release_mass_kg'] if released else None,
            separation_speed_m_s=stack.config[i].get('separation_speed_m_s', 0.) if released else None,
            thrust_peak_n=float(max(m.thrust))*thrust_scale,
            status='not_ignited' if not ignited else 'separated' if released else
                   'burned_out' if burned else 'burning',
        ))
    return history


def attach_stages(run, result, observation_times=None):
    from .separation import detached_booster, peak_from_ignition
    stack = run.motor
    summary = result['summary']
    children = result['boosters'] = []
    summary.setdefault('primary_apogee_m', summary['apogee_m'])
    summary.setdefault('primary_apogee_time_s', summary['apogee_time_s'])
    for i, cfg in enumerate(stack.config):
        child = detached_booster(run, i, cfg, result, observation_times)
        children.append(child)
        for k in ('status', 'mass_kg', 'east_m', 'north_m', 'landing_time_s', 'landing_speed_m_s',
                  'apogee_time_s', 'apogee_m', 'release_time_s', 'landing_energy_j', 'opening_load_estimate_n'):
            summary[f'booster_{i+1}_{k}'] = peak_from_ignition(child) if k == 'apogee_m' else child[k]
        peak = summary[f'booster_{i+1}_apogee_m']
        if peak is not None and peak > summary['apogee_m']:
            summary.update(apogee_m=peak, apogee_time_s=child['apogee_time_s'])
            summary['highest_section'] = f'booster_{i+1}'
            if 'peak_height_m' in summary:
                summary['peak_height_m'] = summary['apogee_m']
        if child['status'] not in ('landed', 'not_released') and not run.ascent_only:
            run.warnings.append(f'第 {i+1} 级未算到着地，未外推落点。')
    result['stage_history'] = stage_history(run, children)
    summary['attached_impulse_ns'] = sum(item['attached_impulse_ns'] for item in result['stage_history'])
    summary['detached_impulse_ns'] = sum(item['detached_impulse_ns'] for item in result['stage_history'])
    summary['stage_count'] = len(stack.motors)
    summary['stage_separations'] = len(run.dropped)
    summary['initial_mass_kg'] = run.start['mass'].mass_kg
    summary['launch_thrust_weight_ratio'] = (stack.motors[0].total_impulse_ns*run.dynamics.tf
        /stack.motors[0].burnout_time/summary['initial_mass_kg']/9.80665)


def check_recovery(project, flight):
    """Apply the same landing screens to all detached motor stages."""
    from .recovery_metrics import _screen
    from .launch_rules import evaluate_rules
    for i, child in enumerate(flight['boosters'], 1):
        if child.get('contact_at_release'):
            _screen(flight, dict(id=f'booster_{i}_contact_at_release', metric='airtime_s', value=0.,
                                 category='safety', severity='fail',
                                 message=f'第 {i} 级在分离瞬间接触地面，未形成独立飞行段。'))
        elif child['status'] == 'landed':
            for rule in evaluate_rules(child, project['site_rules']):
                if rule['metric'] in ('landing_speed_m_s', 'landing_energy_j') and rule['category']=='safety':
                    rule.update(id=f'booster_{i}_'+rule['id'], message=f'第 {i} 级 · '+rule['message'])
                    _screen(flight, rule)
        elif flight['status']=='landed' and child['status']!='not_released':
            _screen(flight, dict(id=f'booster_{i}_incomplete', metric='landing_speed_m_s', value=None,
                                 category='safety', severity='fail', message=f'第 {i} 级未取得完整着陆结果。'))
