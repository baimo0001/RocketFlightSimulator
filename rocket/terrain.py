"""Local ENU raster, node heights relative to the launch pad. No network access."""
import csv
import math
from pathlib import Path

from .project import ProjectError


def _number(v):
    return type(v) in (int, float) and math.isfinite(v)


class Terrain:
    def __init__(self, data, altitude=0.):
        if not isinstance(data, dict) or set(data) != {'east_m', 'north_m', 'elevations_m'}:
            raise ProjectError('地形需要 east_m、north_m 坐标和 elevations_m 高程矩阵。')
        self.x, self.y, self.grid = data['east_m'], data['north_m'], data['elevations_m']
        for axis in (self.x, self.y):
            if not (isinstance(axis, list) and len(axis) >= 2 and all(map(_number, axis))
                    and axis[0] < 0 < axis[-1] and all(a < b for a, b in zip(axis, axis[1:], strict=False))):
                raise ProjectError('地形坐标须严格递增且发射点 (0, 0) 位于网格内部。')
        if (not isinstance(self.grid, list) or len(self.grid) != len(self.y)
                or any(not isinstance(row, list) or len(row) != len(self.x)
                       or not all(map(_number, row)) for row in self.grid)):
            raise ProjectError('地形高程缺失或矩阵尺寸与坐标不符。')
        self.origin = 0.
        self.origin = self.height(0., 0.)
        self.maximum = max(map(max, self.grid))-self.origin
        if min(map(min, self.grid))-self.origin+altitude < -500 or self.maximum+altitude > 20000:
            raise ProjectError('地形海拔超出大气模型范围。')

    def height(self, east, north):
        # Clamp only for provisional RHS evaluations. The edge is a terminal event.
        from bisect import bisect_right
        x, y = self.x, self.y
        e, n = min(x[-1], max(x[0], east)), min(y[-1], max(y[0], north))
        i = min(len(x)-2, bisect_right(x, e)-1)
        j = min(len(y)-2, bisect_right(y, n)-1)
        u, v = (e-x[i])/(x[i+1]-x[i]), (n-y[j])/(y[j+1]-y[j])
        lo, hi = self.grid[j], self.grid[j+1]
        return (1-v)*((1-u)*lo[i]+u*lo[i+1])+v*((1-u)*hi[i]+u*hi[i+1])-self.origin

    def clearance(self, t, state, offset=0.):
        return state[2] - (self.height(state[0], state[1]) - offset)

    def edge(self, t, state):
        e, n = state[0], state[1]
        return min(e-self.x[0], self.x[-1]-e, n-self.y[0], self.y[-1]-n)

    def fields(self, state, offset=0.):
        ground = float(self.height(state[0], state[1])) - offset
        return dict(ground_m=ground, agl_m=max(0., float(state[2])-ground),
                    altitude_m=float(state[2]))

    def first_contact(self, sol, landing_index, offset=0.):
        """Check interior cell boundaries as well as solver endpoints for thin ridges."""
        import numpy as np
        from bisect import bisect_left, bisect_right
        from scipy.optimize import brentq, minimize_scalar
        candidates = np.flatnonzero(np.minimum(sol.y[2, :-1], sol.y[2, 1:]) <= self.maximum-offset+1.e-7)
        if not len(candidates):
            return

        def gap(t):
            return self.clearance(t, sol.sol(t), offset)

        for k in candidates:
            a, b = map(float, sol.t[k:k+2])
            if b <= a:
                continue
            cuts = [a, b]
            for j, axis in enumerate((self.x, self.y)):
                low, high = sorted(sol.y[j, k:k+2])
                for level in axis[bisect_right(axis, low):bisect_left(axis, high)]:
                    cuts.append(brentq(lambda t, j=j, level=level: sol.sol(t)[j]-level, a, b))
            cuts.sort()
            for left, right in zip(cuts, cuts[1:], strict=False):
                if right-left <= 1.e-12:
                    continue
                start, end = gap(left), gap(right)
                if start <= 0.:
                    continue
                mid = (left+right)*.5
                middle = gap(mid)
                if middle <= 0:
                    right = mid
                elif end > 0:
                    # A bilinear saddle can cross the path twice in one cell.
                    if 4*middle >= 2*(start+end)-abs(start-end):
                        continue
                    minimum = minimize_scalar(gap, bounds=(left, right), method='bounded',
                                              options={'xatol': 1.e-12})
                    if minimum.fun > 0:
                        continue
                    right = minimum.x
                hit = brentq(gap, left, right, xtol=1.e-12)
                if hit >= sol.t[-1]-1.e-10 and len(sol.t_events[landing_index]):
                    return
                stop = np.searchsorted(sol.t, hit)
                state = sol.sol(hit)
                sol.t = np.r_[sol.t[:stop], hit]
                sol.y = np.column_stack((sol.y[:, :stop], state))
                for i, times in enumerate(sol.t_events):
                    if i == landing_index:
                        sol.t_events[i], sol.y_events[i] = np.array([hit]), np.array([state])
                    else:
                        keep = times < hit
                        sol.t_events[i] = times[keep]
                        sol.y_events[i] = sol.y_events[i][keep]
                return


class GroundWind:
    """Evaluate an existing wind profile at the local height above ground."""
    def __init__(self, base, ground):
        self.base, self.ground = base, ground
        self.gusts = getattr(base, 'gusts', ())
        self.step = getattr(base, 'step', None)

    def velocity(self, t, position):
        x, y, z = position
        return self.base.velocity(t, (x, y, max(0., z-self.ground.height(x, y))))


def read_dem(path, origin_east=0., origin_north=0.):
    """XYZ CSV or ESRI ASCII. Input coordinates and elevation must already be in metres."""
    path = Path(path)
    try:
        with path.open(encoding='utf-8-sig', newline='') as stream:
            if path.suffix.lower() == '.csv':
                samples = {}
                for row in csv.DictReader(stream):
                    point = float(row['east_m'])-origin_east, float(row['north_m'])-origin_north
                    if point in samples:
                        raise ProjectError('地形 CSV 坐标重复。')
                    samples[point] = float(row['elevation_m'])
                x, y = (sorted({p[i] for p in samples}) for i in range(2))
                if len(x)*len(y) != len(samples):
                    raise ProjectError('地形 CSV 必须覆盖完整规则网格。')
                grid = [[samples[e, n] for e in x] for n in y]
            else:
                header = {}
                for _ in range(5):
                    name, value = next(stream).split()
                    header[name.lower()] = float(value)
                step = header['cellsize']
                if step <= 0 or any(not header[k].is_integer() or not 2 <= header[k] <= 1000000
                                    for k in ('ncols', 'nrows')):
                    raise ProjectError('ASCII Grid 行列数或间距无效。')
                def axis(key, size, origin):
                    start = (header[key+'center'] if key+'center' in header
                             else header[key+'corner']+.5*step)
                    return [start-origin+i*step for i in range(int(size))]
                x = axis('xll', header['ncols'], origin_east)
                y = axis('yll', header['nrows'], origin_north)
                grid, nodata = [], -9999.
                for line in stream:
                    fields = line.split()
                    if not fields:
                        continue
                    if fields[0].lower() == 'nodata_value':
                        nodata = float(fields[1])
                        continue
                    values = list(map(float, fields))
                    if nodata in values:
                        raise ProjectError('地形存在 NODATA 空洞，请先补齐。')
                    grid.append(values)
                grid.reverse()
    except ProjectError:
        raise
    except (OSError, StopIteration, KeyError, TypeError, IndexError, ValueError, csv.Error) as exc:
        raise ProjectError('无法读取地形，请使用米制 ASCII Grid 或 east_m,north_m,elevation_m CSV。') from exc
    data = dict(east_m=x, north_m=y, elevations_m=grid)
    Terrain(data)
    return data
