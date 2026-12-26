"""Stretch a trial's motor history without changing its total impulse."""
from dataclasses import replace

from .project import ProjectError


BURN_TIME_LIMITS = (.5, 2.)


def apply_burn_duration(motor, environment):
    """Return a trial-local motor and consume the duration override only once.

    A time stretch f gives F'(t) = F(t/f)/f and m'(t) = m(t/f). Both
    mass interpolators derive their flow from these arrays. The independent
    thrust_factor is still applied by flight dynamics. Nested risk comparisons
    receive this motor, so they must not apply the duration override again.
    """
    if 'burn_time_factor' not in environment:
        return motor, environment
    env = dict(environment)
    factor = env.pop('burn_time_factor')
    low, high = BURN_TIME_LIMITS
    if (isinstance(factor, bool) or not isinstance(factor, (int, float))
            or not low <= factor <= high):
        raise ProjectError(f'燃时倍率须在 {low:g} 至 {high:g} 之间')
    if factor == 1.:
        return motor, env
    # For a computed motor the nominal mass flux is proportional to pressure.
    # This is a perturbation of the recorded curve, not a new chamber solve.
    pressure = None if motor.pressure is None else motor.pressure / factor
    scaled = replace(motor, time=motor.time * factor, thrust=motor.thrust / factor,
                     pressure=pressure)
    return scaled, env
