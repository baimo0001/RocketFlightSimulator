"""Avoid per-stage Python callbacks on smooth, step-limited RK45 segments."""

from types import SimpleNamespace

import numpy as np
import scipy
from scipy.integrate import OdeSolution, RK45

try:
    from scipy.integrate._ivp.ivp import handle_events
    from ._point import CappedStep
except ImportError:  # Source-only runs and older native extensions.
    CappedStep = None


def supported(events):
    # The scratch tableau and controller policy are specific to the pinned SciPy.
    return (CappedStep is not None and scipy.__version__ == "1.14.1"
            and all(e.terminal is True and e.direction in (-1, 1) for e in events))


def solve(point, rhs, start, stop, state, events, step, rtol, atol, check_cancel):
    """Use SciPy initialisation, adaptive steps, dense output and root finding.

    Our eligible segments only have directed terminal events. Instead of
    building several vector masks per time step, test each sign change once.
    """
    solver = RK45(rhs, start, state, stop, max_step=step, rtol=rtol, atol=atol)
    trial = CappedStep(point, solver)
    times, states, parts = [start], [state], []
    hits = [[] for _ in events]
    values = [event(start, state) for event in events]
    while solver.status == "running":
        if len(parts) % 10 == 0:
            check_cancel()
        if not trial.advance():
            message = solver.step()
            if solver.status == "failed":
                return SimpleNamespace(success=False, message=message, nfev=solver.nfev)
        segment = solver.dense_output()
        parts.append(segment)
        t, y = solver.t, solver.y
        active = []
        for i, event in enumerate(events):
            before, after = values[i], event(t, y)
            if (before >= 0 >= after if event.direction < 0 else before <= 0 <= after):
                active.append(i)
            values[i] = after
        if active:
            first = np.ones(len(events))
            indices, roots, _ = handle_events(
                segment, events, np.asarray(active), first, first, solver.t_old, t
            )
            t = roots[0]
            y = segment(t)
            hits[indices[0]].append(t)
        times.append(t)
        states.append(y)
        if active:
            break
    ts = np.asarray(times)
    return SimpleNamespace(success=True, nfev=solver.nfev, t=ts,
                           y=np.asarray(states).T, t_events=hits,
                           sol=OdeSolution(ts, parts))
