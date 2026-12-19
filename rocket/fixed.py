"""Experimental, deterministic DOP853 mesh for built-in standard B flights.

Use the installed SciPy tableau only. The compiled loop takes no adaptive
solver steps. Accepted segments still pass through the shared T_n/20 guard.
"""
import math
from types import SimpleNamespace

import numpy as np
from scipy.integrate._ivp.rk import DOP853
from scipy.interpolate import CubicHermiteSpline

from .project import ProjectError

TABLEAU = tuple(np.ascontiguousarray(x) for x in (DOP853.A, DOP853.B, DOP853.C))


def mesh(start, end, step, gust_step):
    """Split exactly at gust knots and keep a fixed subdivision in each cell."""
    if gust_step is None:
        return np.linspace(start, end, math.ceil((end-start)/step)+1)
    first = math.floor(start/gust_step)+1
    last = math.ceil(end/gust_step)
    seams = np.arange(first, last)*gust_step
    seams = seams[(seams > start+1e-12) & (seams < end-1e-12)]
    edges = np.r_[start, seams, end]
    widths = np.diff(edges)
    counts = np.maximum(1, np.ceil(widths/step-1e-10)).astype(int)
    ix = np.repeat(np.arange(len(widths)), counts)
    starts = np.cumsum(counts)-counts
    return np.r_[edges[ix]+widths[ix]*((np.arange(len(ix))-starts[ix])/counts[ix]), end]


def first_root(events, times, states, slopes):
    hits = []
    for number, event in enumerate(events):
        values = event.direction*event(times, states.T)
        crossings = np.flatnonzero((values[:-1] <= 0.) & (values[1:] >= 0.))
        if crossings.size:
            hits.append((int(crossings[0]), number))
    if not hits:
        return None
    index = min(hits)[0]
    span = slice(index, index+2)
    segment = CubicHermiteSpline(times[span], states[span], slopes[span])
    roots = []
    for i, number in hits:
        if i != index:
            continue
        event = events[number]
        low, high = times[span]
        for _ in range(44):
            mid = (low+high)*.5
            if event.direction*event(mid, segment(mid)) >= 0.:
                high = mid
            else:
                low = mid
        roots.append((float(high), number))
    time, number = min(roots)
    return index, number, time, segment(time), segment(time, 1)


def solve(point, start, end, state, events, guided, phase, step, gust_step, check_cancel, *, refine=1):
    if type(refine) is not int or refine not in (1, 2, 4, 8):
        raise ProjectError("固定网格细分倍数应为 1、2、4 或 8")
    # Bound the temporary buffers independently of the flight time limit.
    step = min(step, .001 if guided else .005 if phase in ('boost', 'inflation') else .02)
    pieces = []
    markers = [[] for _ in events]
    calls = 0
    while start < end:
        check_cancel()
        target = min(end, start+128*step)
        if target <= start:
            raise ProjectError('固定步长积分未推进')
        times = mesh(start, target, step, gust_step)
        # Subdivide the existing cells, preserving knots and chunk boundaries.
        if refine != 1:
            times = np.r_[np.linspace(times[:-1], times[1:], refine, endpoint=False, axis=1).ravel(), target]
        values, slopes = point.steps(times, np.ascontiguousarray(state), guided, *TABLEAU)
        calls += 12*(len(times)-1)+1
        root = first_root(events, times, values, slopes)
        if root:
            i, number, t, y, f = root
            markers[number].append(t)
            times, values, slopes = times[:i+2], values[:i+2], slopes[:i+2]
            times[-1], values[-1], slopes[-1] = t, y, f
        if not (np.isfinite(values).all() and np.isfinite(slopes).all()):
            raise ProjectError('固定步长积分产生非有限状态')
        pieces.append((times, values, slopes) if not pieces else (times[1:], values[1:], slopes[1:]))
        if root:
            break
        start, state = target, values[-1]
    ts, ys, fs = (np.concatenate(part) for part in zip(*pieces, strict=True))
    spline = CubicHermiteSpline(ts, ys, fs)
    return SimpleNamespace(t=ts, y=ys.T, sol=lambda t: spline(t).T, nfev=calls, t_events=markers, success=True)
