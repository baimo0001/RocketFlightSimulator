"""Experimental, deterministic DOP853 mesh for built-in standard B flights.

Use the installed SciPy tableau only. The compiled loop takes no adaptive
solver steps. Accepted segments still pass through the shared T_n/20 guard.
"""

import math
from types import SimpleNamespace

import numpy as np
from scipy.integrate._ivp.rk import DOP853
from scipy.interpolate import CubicHermiteSpline
from scipy.optimize import brentq

from .project import ProjectError

TABLEAU = tuple(np.ascontiguousarray(x) for x in (DOP853.A, DOP853.B, DOP853.C))


class UnsafeFixedStep(ProjectError):
    """Discard this entire trajectory before retrying with an adaptive solver."""


def check_recovery_step(point, time, state, step, full_cda):
    if not full_cda:
        return
    # Use the same compiled wind, atmosphere and sampled mass as the RHS.
    # 2q / |v_rel| = rho * |v_rel|. Opening is a segment boundary, so the
    # set of triggered devices stays constant even while their area ramps.
    info = point.point(time, state, True)
    speed = info["speed"]
    mass = info["mass"].mass_kg
    if not (math.isfinite(speed) and math.isfinite(mass) and mass > 0):
        raise UnsafeFixedStep("固定网格开伞状态无效")
    rate = 2 * info["q"] * full_cda / (mass * speed) if speed else 0.0
    if not 0 <= step * rate <= 1:
        raise UnsafeFixedStep("开伞后阻力变化过快，固定网格步长超限")


def mesh(start, end, step, gust_step):
    """Split exactly at gust knots and keep a fixed subdivision in each cell."""
    if gust_step is None:
        return np.linspace(start, end, math.ceil((end - start) / step) + 1)
    first = math.floor(start / gust_step) + 1
    last = math.ceil(end / gust_step)
    seams = np.arange(first, last) * gust_step
    seams = seams[(seams > start + 1e-12) & (seams < end - 1e-12)]
    edges = np.r_[start, seams, end]
    widths = np.diff(edges)
    counts = np.maximum(1, np.ceil(widths / step - 1e-10)).astype(int)
    ix = np.repeat(np.arange(len(widths)), counts)
    starts = np.cumsum(counts) - counts
    return np.r_[
        edges[ix] + widths[ix] * ((np.arange(len(ix)) - starts[ix]) / counts[ix]), end
    ]


def _shoot(event, times, states, slopes, index, advance, *, bracket=None):
    """Bracket in one mesh cell. Integrate every trial from its same left state."""
    left, right = times[index : index + 2]
    samples = {
        left: (states[index], slopes[index]),
        right: (states[index + 1], slopes[index + 1]),
    }

    def residual(t):
        if t not in samples:
            y, f = advance(np.array([left, t]), states[index])
            samples[t] = y[-1], f[-1]
        return event(t, samples[t][0])

    lo, hi = bracket if bracket is not None else (left, right)
    root = brentq(residual, lo, hi, xtol=1.0e-15)
    y, f = samples[root]
    return root, y, f


def first_root(events, times, states, slopes, advance):
    hits = []
    for number, event in enumerate(events):
        values = event.direction * event(times, states.T)
        crossings = np.flatnonzero((values[:-1] <= 0.0) & (values[1:] >= 0.0))
        if crossings.size:
            hits.append((int(crossings[0]), number))
    if not hits:
        return None
    index = min(hits)[0]
    roots = []
    for i, number in hits:
        if i == index:
            t, y, f = _shoot(events[number], times, states, slopes, i, advance)
            roots.append((t, number, y, f))
    time, number, y, f = min(roots)
    return index, number, time, y, f


def _friction_brackets(signals, point, times, states, slopes, advance):
    """Screen same-sign cells for a pair of crossings around the midpoint."""
    data = signals(point, times, states)
    if data is None or len(times) < 2:
        return
    # Hermite is only a cheap screen. Confirm a hidden sign change by a
    # single DOP853 step before passing either half to the shooting solver.
    mids = times[:-1] + 0.5 * np.diff(times)
    half = 0.5 * (states[:-1] + states[1:]) + (
        np.diff(times)[:, None] / 8 * (slopes[:-1] - slopes[1:])
    )
    mid = signals(point, mids, half)[:, :2]
    a, b = data[:-1, :2], data[1:, :2]
    crossing = a * b < 0.0
    hidden = (a * mid < 0.0) | (mid * b < 0.0)
    cells, branches = np.nonzero(crossing | hidden)
    for i, j in zip(cells, branches, strict=True):
        left, right = times[i : i + 2]
        if crossing[i, j]:
            yield i, j, (left, right)
            continue
        t = mids[i]
        if not left < t < right:
            continue
        y, _ = advance(np.array([left, t]), states[i])
        value = signals(point, np.array([t]), y[-1:])[0, j]
        if a[i, j] * value < 0.0:
            yield i, j, (left, t)
        if value * b[i, j] < 0.0:
            yield i, j, (t, right)


def _friction_root(signals, point, times, states, slopes, advance, stop):
    """Find the earliest active smooth/rough switch preceding a terminal event."""
    candidates = _friction_brackets(
        signals, point, times[:stop], states[:stop], slopes[:stop], advance
    )
    best = None
    for i, branch, bracket in candidates:
        if best is not None and i > best[0]:
            break

        def residual(t, y, column=branch):
            return signals(point, np.array([t]), y[None, :])[0, column]

        t, y, _ = _shoot(residual, times, states, slopes, i, advance, bracket=bracket)
        # Avoid repeatedly restarting at the same switch after round-off.
        tol = 16 * np.finfo(float).eps * max(1.0, abs(t))
        if not times[i] + tol < t < times[i + 1] - tol:
            continue
        mach = signals(point, np.array([t]), y[None, :])[0, 2]
        active = mach < 1.2 if branch == 0 else mach > 0.8
        if active and (best is None or t < best[1]):
            # Keep a verified interior witness across the restart. Otherwise
            # the second crossing may precede the new cell's midpoint.
            best = i, t, y, bracket[1]
    return best


def _block(point, times, initial, events, advance, check_cancel, switches):
    """Keep the original right-hand knots, reshooting only after a new switch."""
    try:
        from ._point import friction_signals
    except ImportError as e:
        raise ProjectError("固定网格需要重新编译当前版本的计算扩展") from e
    parts = []
    while True:
        states, slopes = advance(times, initial)
        event = first_root(events, times, states, slopes, advance)
        stop = event[0] + 2 if event else len(times)
        switch = _friction_root(
            friction_signals, point, times, states, slopes, advance, stop
        )
        if switch is None or (event and switch[1] >= event[2]):
            if event:
                i, _, t, y, f = event
                count = i + 1 if t == times[i] else i + 2
                times, states, slopes = times[:count], states[:count], slopes[:count]
                times[-1], states[-1], slopes[-1] = t, y, f
            if not parts:
                return times, states, slopes, event
            parts.append((times, states, slopes))
            ts, ys, fs = (np.concatenate(part) for part in zip(*parts, strict=True))
            return ts, ys, fs, event
        check_cancel()
        i, t, initial, witness = switch
        switches.append(t)
        parts.append((times[: i + 1], states[: i + 1], slopes[: i + 1]))
        # The new derivative at t is obtained by the next DOP853 call.
        tail = times[i + 1 :]
        times = np.r_[t, witness, tail] if t < witness < tail[0] else np.r_[t, tail]


def solve(
    point,
    start,
    end,
    state,
    events,
    guided,
    phase,
    step,
    gust_step,
    check_cancel,
    *,
    refine=1,
    full_cda=0.0,
):
    if type(refine) is not int or refine not in (1, 2, 4, 8):
        raise ProjectError("固定网格细分倍数应为 1、2、4 或 8")
    # Bound the temporary buffers independently of the flight time limit.
    step = min(
        step, 0.001 if guided else 0.005 if phase in ("boost", "inflation") else 0.02
    )
    pieces = []
    switches = []
    markers = [[] for _ in events]
    calls = 0

    def advance(nodes, initial):
        nonlocal calls
        calls += 12 * (len(nodes) - 1) + 1
        values, slopes = point.steps(nodes, np.ascontiguousarray(initial), guided, *TABLEAU)
        # Check even shooting probes before interpolation or event detection.
        if not (np.isfinite(values).all() and np.isfinite(slopes).all()):
            raise UnsafeFixedStep("固定步长积分产生非有限状态")
        return values, slopes

    while start < end:
        check_cancel()
        target = min(end, start + 128 * step)
        if target <= start:
            raise ProjectError("固定步长积分未推进")
        check_recovery_step(point, start, state, step / refine, full_cda)
        times = mesh(start, target, step, gust_step)
        # Subdivide the existing cells, preserving knots and chunk boundaries.
        if refine != 1:
            times = np.r_[
                np.linspace(
                    times[:-1], times[1:], refine, endpoint=False, axis=1
                ).ravel(),
                target,
            ]
        times, values, slopes, root = _block(
            point, times, state, events, advance, check_cancel, switches
        )
        if root:
            markers[root[1]].append(root[2])
        pieces.append(
            (times, values, slopes)
            if not pieces
            else (times[1:], values[1:], slopes[1:])
        )
        if root:
            break
        start, state = target, values[-1]
    ts, ys, fs = (np.concatenate(part) for part in zip(*pieces, strict=True))
    if len(ts) == 1:
        # An event can already be active at the initial state.
        def constant(t):
            return np.broadcast_to(ys[0], np.shape(t) + (ys.shape[1],)).T

        return SimpleNamespace(
            t=ts,
            y=ys.T,
            sol=constant,
            nfev=calls,
            t_events=markers,
            success=True,
            friction_nodes_s=tuple(switches),
        )
    spline = CubicHermiteSpline(ts, ys, fs)
    return SimpleNamespace(
        t=ts,
        y=ys.T,
        sol=lambda t: spline(t).T,
        nfev=calls,
        t_events=markers,
        success=True,
        friction_nodes_s=tuple(switches),
    )
