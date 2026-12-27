"""Mechanical properties and configuration of an independently flying section.

Lengths are in metres. Axial positions increase aft from a section's nose.
The aligned body frame used by the integrator has positive Z towards the nose.
"""
from dataclasses import dataclass
import math

from .project import ProjectError


def section_defaults(project, name, stage=None):
    """Return editable defaults, independent of Tk and the numerical backend."""
    if name == 'booster':
        length = stage['length_m']
    else:
        config = project['separation']
        pos = config[name + '_position_m']
        parts = project['body']['parts']
        match = next((part.get('length_m') for part in parts
                      if abs(part['position_m']-pos) < 1.e-8 and part.get('length_m')), None)
        length = match or min(project['body']['length_m'], 2.*project['body']['diameter_m'])
    options = dict(length_m=length, angular_damping=.20, roll_damping=.12, roll_moment=0.)
    if name != 'payload':
        options.update(axial_cd=.65, normal_cd=1.05, cp_fraction=.55, attachment_fraction=.35)
    return options


def section_config(project, name, stage=None):
    defaults = section_defaults(project, name, stage)
    supplied = (stage.get('detached', {}) if name == 'booster'
                else project['separation'].get(name+'_body', {}))
    if not isinstance(supplied, dict) or set(supplied)-defaults.keys():
        raise ProjectError(f'{name} 分离刚体配置含未知字段或格式无效。')
    if name == 'booster' and supplied.get('length_m', stage['length_m']) != stage['length_m']:
        raise ProjectError('分离后的级长必须与该动力级长度一致。')
    config = {**defaults, **supplied}
    for key, value in config.items():
        if type(value) not in (float, int) or not math.isfinite(value):
            raise ProjectError(f'{name} 的 {key} 需要有限数值。')
        if key == 'length_m':
            valid = value > 0 and (name == 'booster' or value <= project['body']['length_m'])
        elif key.endswith('_fraction'):
            valid = 0. <= value <= 1.
        elif key == 'roll_moment':
            valid = abs(value) <= 2.
        else:
            valid = 0. <= value <= 50.
        if not valid:
            raise ProjectError(f'{name} 分离刚体参数 {key} 超出范围。')
    return config


def cylinder(mass, length, radius):
    """Principal moments of a thin cylindrical shell about its own centre."""
    axial = mass*radius**2
    transverse = mass*length**2/12.+.5*axial
    return transverse, transverse, axial


@dataclass(frozen=True)
class Body:
    """Mass properties at one instant, with CG in the common nose datum."""
    mass: float
    cg: float
    inertia: tuple

    def __post_init__(self):
        if not all(math.isfinite(x) and x > 0. for x in (self.mass, *self.inertia)):
            raise ProjectError('分离段质量与三轴转动惯量必须为正，请检查分段尺寸、质量和惯量倍率。')
        if not math.isfinite(self.cg):
            raise ProjectError('分离段重心无效。')


def released_parts(project, env):
    """Resolve the carrier's removable bodies, excluding powered stages."""
    sep = project['separation']
    if not sep['enabled']:
        return {}
    radius = project['body']['diameter_m']/2.
    parts = {}
    for name, present in (('payload', sep['payload_mass_kg'] > 0.), ('upper', sep['layout']=='split')):
        if present:
            mass = sep[name+'_mass_kg']*env.get('mass_factor', 1.)
            length = section_config(project, name)['length_m']
            cg = sep[name+'_position_m']+env.get('cg_shift_m', 0.)
            parts[name] = Body(mass, cg, cylinder(mass, length, radius))
    return parts


def split_state(time, state, parent, retained, children, relative):
    """Split a single rigid state at the section CGs and balance internal impulses.

    'relative' gives the requested increments in ENU relative to the retained CG,
    in addition to the rigid rotational velocity at each CG. An off-axis ejection
    imparts the equal and opposite angular impulse to the retained body.
    """
    import numpy as np
    from .rigid import basis, normalized

    pre = np.array(state, dtype=float, copy=True)
    pre[6:10] = normalized(pre[6:10])
    rotation = np.asarray(basis(pre[6:10])).T
    axis = rotation[:, 2]
    omega = rotation @ pre[10:13]
    parts = {'primary': retained, **children}
    velocities = {key: np.asarray(relative.get(key, (0., 0., 0.))) for key in parts}
    recoil = sum(body.mass*velocities[key] for key, body in parts.items())/parent.mass
    states = {}
    angular_kick = np.zeros(3)
    for key, body in parts.items():
        offset = (parent.cg-body.cg)*axis
        added = velocities[key]-recoil
        post = states[key] = pre.copy()
        post[:3] += offset
        post[3:6] += np.cross(omega, offset)+added
        angular_kick += np.cross(offset, body.mass*added)
    states['primary'][10:13] -= (rotation.T @ angular_kick)/retained.inertia

    # Re-evaluate the balances from the actual output states, in the original
    # translating CG frame. Do not assume that the inertia partition was correct.
    mass_delta = sum(body.mass for body in parts.values())-parent.mass
    first, linear = np.zeros(3), np.zeros(3)
    angular = -(rotation @ (pre[10:13]*parent.inertia))
    for key, body in parts.items():
        post = states[key]
        dr = post[:3]-pre[:3]
        dp = body.mass*(post[3:6]-pre[3:6])
        first += body.mass*dr
        linear += dp
        angular += rotation @ (post[10:13]*body.inertia)+np.cross(dr, dp)
    check = dict(section='+'.join(sorted(children, reverse=True)), time_s=float(time),
                 mass_error_kg=abs(float(mass_delta)), cg_error_m=math.hypot(*first)/parent.mass,
                 linear_error_kg_m_s=math.hypot(*linear), angular_error_kg_m2_s=math.hypot(*angular))
    if (check['mass_error_kg'] > 1.e-10*max(1., parent.mass) or check['cg_error_m'] > 1.e-9
            or check['linear_error_kg_m_s'] > 1.e-9*max(1., parent.mass*math.hypot(*pre[3:6]))
            or check['angular_error_kg_m2_s'] > 1.e-9*max(1., math.hypot(*(pre[10:13]*parent.inertia)))):
        raise ProjectError('分离前后的质量、重心或动量不守恒，请检查分段参数。')
    return states, check
