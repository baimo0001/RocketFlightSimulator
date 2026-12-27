"""Mass, nose-referenced CG and transverse inertia of thin cylindrical parts."""
import bisect
from typing import NamedTuple


class MassState(NamedTuple):
    mass_kg: float
    cg_m: float
    inertia_kg_m2: float
    mass_flow_kg_s: float


def _dry_moments(project):
    body, engine = project['body'], project['motor']
    radius = body['diameter_m']/2
    parts = [(part['mass_kg'], part['position_m'], part.get('length_m', 0.),
              part.get('radius_m', radius)) for part in body['parts']]
    parts.append((engine['dry_mass_kg'], engine['position_m'],
                  engine.get('length_m', .1), engine.get('diameter_m', .024)/2))
    return (sum(m for m, x, length, r in parts),
            sum(m*x for m, x, length, r in parts),
            sum(m*(x*x+length*length/12+r*r/2) for m, x, length, r in parts))


class MassModel:
    def __init__(self, project, motor, mass_factor=1., cg_shift_m=0.):
        body, engine = project['body'], project['motor']
        self.motor, self.factor, self.shift = motor, mass_factor, cg_shift_m
        self.length=body['length_m']
        self.dry, self.moment, self.second = _dry_moments(project)
        self.fuel_x = engine['propellant_position_m']
        self.fuel_intrinsic = engine.get('length_m', .1)**2/12+engine.get('diameter_m', .024)**2/8
        self.times = tuple(map(float, motor.time))
        self.remaining = tuple(map(float, motor.remaining))

    def at(self, time_s):
        thrust, remaining, _ = self.motor.at(time_s)
        mass = self.dry+remaining
        cg = (self.moment+remaining*self.fuel_x)/mass
        if not 0<=cg+self.shift<=self.length:
            from .project import ProjectError
            raise ProjectError('抽样后的重心超出箭体长度，不能作为有效试验')
        inertia = self.second+remaining*(self.fuel_x*self.fuel_x+self.fuel_intrinsic)-mass*cg*cg
        flow = 0.
        if 0 <= time_s < self.times[-1]:
            if self.motor.mode == 'curve_proportional':
                flow = self.motor.propellant_mass_kg/self.motor.total_impulse_ns*thrust
            else:
                i = min(max(bisect.bisect_right(self.times, time_s)-1, 0), len(self.times)-2)
                flow = max(0., (self.remaining[i]-self.remaining[i+1])/(self.times[i+1]-self.times[i]))
        return MassState(mass*self.factor, cg+self.shift, max(inertia*self.factor, 1e-12), flow*self.factor)


class SeparatingMass:
    """Remove already-listed masses once, including intrinsic inertia in rigid mode.

    The mass multiplier and CG translation apply to the entire stack. Keep
    time in the lookup so sampling the past cannot see the post-release mass.
    """

    def __init__(self, loaded, project, env, deployments):
        from .project import ProjectError
        self.loaded, self.deployments = loaded, deployments
        self.length = project['body']['length_m']
        config = project['separation']
        names = ['payload'] if config['payload_mass_kg'] != 0 else []
        if config['layout'] == 'split':
            names.append('upper')
        factor, shift = env.get('mass_factor', 1.), env.get('cg_shift_m', 0.)
        points = {}
        for name in names:
            mass = config[name + '_mass_kg']
            position = config[name + '_position_m']
            if not (mass > 0. and 0. <= position <= self.length):
                raise ProjectError('分离物质量须为正，位置须在箭体长度内。')
            points[name] = mass*factor, position+shift
        self.part_masses = {name: point[0] for name, point in points.items()}
        self.removed = sum(self.part_masses.values())
        if not points:
            self.center = self.inertia = 0.
            return
        if not 0. < self.removed < sum(x['mass_kg'] for x in project['body']['parts'])*factor:
            raise ProjectError('载荷和独立上段质量之和须小于部件表总质量，且已计入各部件。')
        self.center = sum(m*x for m, x in points.values())/self.removed
        self.inertia = sum(m*(x-self.center)**2 for m, x in points.values())
        if 'rigid_body' in project:
            from .section_model import released_parts
            self.inertia += sum(part.inertia[0] for part in released_parts(project, env).values())

    def subtract(self, state):
        from .project import ProjectError
        # Parallel-axis theorem about the attached CG. Match _point.pyx.
        mass = state.mass_kg - self.removed
        if not mass > 0.:
            raise ProjectError('分离后箭体质量必须为正。')
        offset = state.cg_m - self.center
        cg = state.cg_m + self.removed*offset/mass
        inertia = (state.inertia_kg_m2 - self.inertia
                   - self.removed*offset*offset*state.mass_kg/mass)
        if not (0. <= cg <= self.length and inertia > 0.):
            raise ProjectError('分离后箭体重心或惯量无效，请核对部件表与分离物的质量和位置。')
        return MassState(mass, cg, inertia, state.mass_flow_kg_s)

    def at(self, time_s):
        state = self.loaded.at(time_s)
        release = self.deployments.get('primary')
        return self.subtract(state) if self.removed and release is not None and time_s >= release else state


def validate_separation_mass(project):
    """Check the most restrictive (propellant exhausted) retained state."""
    separating = SeparatingMass(None, project, {}, {})
    if not separating.removed:
        return
    mass, moment, second = _dry_moments(project)
    cg = moment/mass
    loaded = MassState(mass, cg, second-mass*cg*cg, 0.)
    retained = separating.subtract(loaded)
    if 'rigid_body' in project:
        from .rigid import RigidBody
        RigidBody(project, {}).inertia(retained, 0., primary=loaded.inertia_kg_m2, released=True)
