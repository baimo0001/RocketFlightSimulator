"""Fast-path eligibility. All unrecognized providers use the full evaluator."""
import os

from .aerodynamics import ConstantDrag, GeometryDrag
from .dynamics import FlightDynamics
from .wind import ConstantWind, ProfileWind
from .motor import Motor

try:
    from ._point import Point
except ImportError:
    Point=None


def bind(dynamics, custom):
    d=dynamics
    if (Point is None or custom or type(d) is not FlightDynamics or d.rigid is not None or
            os.environ.get('NEBULA_PURE_PYTHON')=='1' or type(d.motor) is not Motor or
            d.mode!='B' or type(d.aero) not in (ConstantDrag, GeometryDrag) or
            type(d.models.wind) not in (ConstantWind, ProfileWind) or getattr(d.models.wind, "up_m_s", 0.) or
            d.models.atmosphere.ground_pressure_pa is not None or
            d.env.get('ablation')):
        return None
    if d.p.get('separation', {}).get('enabled'):
        # Older local extensions still assume the full stack after deployment.
        from . import _point
        if not getattr(_point, 'PAYLOAD_SEPARATION', False):
            return None
    settings=d.p['attitude']
    for side in ('east','north'):
        tilt='thrust_tilt_'+side+'_deg'
        if settings[tilt] or d.env.get(tilt) or settings['thrust_offset_'+side+'_m']:
            return None
    return Point(d).point


try:
    from . import _rigid
except ImportError:
    _rigid = None


def _supported_rigid(d):
    from .environment import Environment
    from .recovery import RecoverySystem
    from .terrain import GroundWind

    wind = d.models.wind
    if type(wind) is GroundWind:
        wind = wind.base
    return (d.rigid is not None and d.mode == 'B' and d.p['attitude']['physics'] == 'standard'
            and not d.reference_damping and not d.env.get('ablation')
            and type(d.aero) in (ConstantDrag, GeometryDrag)
            and type(wind) in (ConstantWind, ProfileWind) and not getattr(wind, 'up_m_s', 0.)
            and type(d.models.atmosphere) is Environment and type(d.models.recovery) is RecoverySystem)


def bind_rigid(dynamics, custom=False):
    """Keep nonstandard equations, supplied initial states and model overrides in Python."""
    if _rigid is None or custom or os.environ.get('NEBULA_PURE_PYTHON') == '1':
        return None
    from .stages import StagedDynamics

    if type(dynamics) is StagedDynamics:
        # Each native phase interpolates the original tables. It cannot call
        # a custom Motor.at() when control moves to a later motor.
        if any(type(m) is not Motor for m in dynamics.motor.motors):
            return None
        if not all(_supported_rigid(d) for d in dynamics.phases):
            return None
        phases = [_rigid.RigidPoint(d, staged=True, terminal=(d is dynamics.phases[-1])).point
                  for d in dynamics.phases]
        index = dynamics.motor.index
        return lambda t, y, summary=False, sample=False: phases[index(t)](t, y, summary, sample)
    if (type(dynamics) is FlightDynamics and type(dynamics.motor) is Motor
            and dynamics.models.mass is None and _supported_rigid(dynamics)):
        return _rigid.RigidPoint(dynamics).point
    return None
