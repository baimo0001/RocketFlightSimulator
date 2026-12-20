"""Replace the accepted state at the burnout boundary, preserving the production clock."""

import numpy as np

from rocket import kernel
from rocket.motor import build_motor
from tools.research.gust_external import check


def replay(e, y_or):
    """Return absolute peak heights after four burnout interventions in one case.

    Repeating the original launch preserves the absolute gust clock and every
    diagnostic used by the step controller. No translation or time reset is made.
    The all-state intervention projects the interpolated axis and angular velocity
    onto the same unit-axis/no-roll manifold as _Flight.transition.
    """
    project = kernel.without_source_fields(e["project"])
    motor = build_motor(project)
    target = np.asarray(y_or, dtype=float).copy()
    check(
        target.shape == (12,) and np.isfinite(target).all() and target[5] > 0,
        "Invalid burnout state",
    )
    norm = np.linalg.norm(target[6:9])
    check(abs(norm - 1) < 1e-3, "Expected near-unit axis")
    target[6:9] /= norm
    target[9:] -= np.dot(target[9:], target[6:9]) * target[6:9]

    def peak(fields):
        flight = kernel._Flight(
            project,
            motor,
            {"skip_risk": True},
            None,
            None,
            None,
            retain_samples=False,
            ascent_only=True,
            stop_at_rail_exit=False,
        )
        event = flight.event
        observed = False

        def intervene(name, time, value):
            nonlocal observed
            if name == "burnout":
                check(
                    not observed
                    and flight.rail_exited
                    and not flight.deployments
                    and abs(time - flight.t) < 1e-9
                    and value is flight.state,
                    "Burnout is not an accepted free-flight boundary",
                )
                observed = True
                value[fields] = target[fields]
            event(name, time, value)

        flight.event = intervene
        status = flight.advance(False)
        check(
            status == "apogee" and observed and flight.peak_z is not None,
            f"{e['id']} failed to reach apex after burnout",
        )
        return float(flight.peak_z)

    return dict(
        base=peak(slice(0, 0)),
        V=peak(slice(3, 6)),
        H=peak(slice(2, 3)),
        all=peak(slice(None)),
    )
