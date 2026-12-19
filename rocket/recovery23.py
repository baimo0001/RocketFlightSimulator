"""Segment solver for the last, fully deployed, unpowered 23.09 descent.

As in OpenRocket's AbstractEulerStepper, acceleration is constant within a
step. This comparison profile uses its own step control. Standard and legacy
simulations always use their original solver and step limits.
"""
import math
from types import SimpleNamespace

import numpy as np


def descent(rhs, start, end, state, names, check_cancel, *, trace=None,
            gust_step_s=None, max_step_s=.5):
    """Keep the acceleration feedback local to the sampled wind.

    The piecewise-linear gust velocity changes slope at absolute multiples
    of its sampling interval. A long step across several knots can miss the
    forcing and feed an aliased acceleration difference into the next step.
    Without sampled gusts retain the original comparison clock exactly.
    """
    limit = .5
    if gust_step_s is not None:
        if not (math.isfinite(gust_step_s) and gust_step_s > 0
                and math.isfinite(max_step_s) and max_step_s > 0):
            raise ValueError("Invalid recovery or gust interval")
        limit = min(limit, max_step_s, gust_step_s)
        knot = math.floor(start / gust_step_s) + 1
    times = [start]
    states = [state.copy()]
    acc = []
    last = None
    t = start
    dt = min(.001, limit)
    hit = False
    while t < end:
        check_cancel()
        y = states[-1]
        a = np.asarray(rhs(t,y)[3:6])
        change = None
        if last is not None:
            change = math.dist(a,last)
            dt = min(limit, max(.001, dt/change)) if change else limit
        last = a
        limited = dt
        dt = min(dt,end-t)
        target = None
        if gust_step_s is not None:
            # Derive every knot from its index. Avoid a spurious near-zero
            # step when a preceding endpoint is within roundoff of a seam.
            tol = 4 * math.ulp(t)
            while knot * gust_step_s <= t + tol:
                knot += 1
            edge = min(end, knot * gust_step_s)
            if t + dt >= edge - 4 * math.ulp(edge):
                target = edge
                dt = edge - t
        if y[2]+dt*(y[5]+.5*dt*a[2]) <= 0:
            # Stable first positive root for a descending point.
            root = math.sqrt(max(0.,y[5]**2-2*a[2]*y[2]))
            dt = 2*y[2]/(root-y[5])
            hit = True
        if trace is not None:
            branch = ('landing' if hit else 'gust_knot' if target is not None and target < end else
                      'segment_end' if dt < limited else
                      'initial' if change is None else 'lower' if limited==.001 else
                      'upper' if limited==limit else 'interior')
            trace.append(dict(time_s=float(t), dt_s=float(dt), change=change, branch=branch))
        value = y.copy()
        value[:3] += dt*(y[3:6]+.5*dt*a)
        value[3:6] += dt*a
        if hit:
            value[2] = 0.
        if not (np.isfinite(value).all() and t+dt>t):
            raise ArithmeticError('兼容模式伞降状态无效')
        t = t + dt if hit or target is None else target
        acc.append(a)
        states.append(value)
        times.append(t)
        if hit:
            break
    ts = np.array(times)
    ys = np.array(states)
    accelerations = np.array(acc)

    def dense(query):
        u = np.atleast_1d(query)
        j = np.clip(np.searchsorted(ts,u,side='right')-1,0,len(accelerations)-1)
        h = (u-ts[j])[:,None]
        values = ys[j]
        values[:,:3] += h*(values[:,3:6]+.5*h*accelerations[j])
        values[:,3:6] += h*accelerations[j]
        return values[0] if np.ndim(query)==0 else values.T

    events = [[t] if name=='landing' and hit else [] for name in names]
    return SimpleNamespace(t=ts,y=ys.T,sol=dense,success=True,t_events=events,nfev=len(acc))
