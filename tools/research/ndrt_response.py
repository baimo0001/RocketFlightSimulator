"""NDRT sensitivity to pre-main descent, vertical air motion and barometric lag.

Research replay only. The fitting objective never uses data below the 50 m
crossing. Post-hoc calculations on the held-out segment are kept separate.
"""

import argparse
import csv
from dataclasses import asdict, dataclass, replace
import math
from pathlib import Path

import numpy as np
from scipy.integrate import odeint
from scipy.io import netcdf_file
from scipy.optimize import brentq, least_squares
from scipy.stats import theilslopes

from rocket.atmosphere import G0
from rocket.kernel import integrate_flight
from rocket.models import build_models
from rocket.recovery import RecoverySystem
from tools.public_flight_validation import SOURCES
from tools.research.descent31 import crossings
from tools.research.ndrt_opening import TRIGGER, Comparison, rmse
from tools.research.ndrt_recovery import broken_line, duration, raven, single
from tools.rules_dataset import write_json

LEVELS = (80, 60, 55, 50, 45, 40, 35, 30, 25)
SPANS = (
    (TRIGGER, 80),
    (80, 50),
    (50, 40),
    (40, 25),
    (60, 50),
    (50, 45),
    (45, 40),
    (40, 35),
    (35, 30),
    (30, 25),
)
GRID = np.arange(0, 25.001, 0.01)
WIND_SCAN = (-3, -2, -1, -0.5, 0, 0.5, 1, 2, 3)
LAG_SCAN = (0, 0.05, 0.1, 0.2, 0.3, 0.5, 0.75, 1)
WEATHER = "ndrt_2020_weather_data_ERA5.nc"


def pre_slope(t, h, trigger, width):
    take = (t >= trigger - width) & (t < trigger)
    dt, y = t[take] - trigger, h[take]
    line = theilslopes(y, dt, method="joint")
    return dict(
        width_s=width,
        n=len(y),
        first_s=t[take][0],
        last_s=t[take][-1],
        down_m_s=-line.slope,
        ols_down_m_s=-np.polyfit(dt, y, 1)[0],
        intercept_m=line.intercept,
        offset_m=line.intercept - TRIGGER,
    )


def rebound_scales(t, h, b, down):
    """Moving background plus a negative pulse. This does not calibrate the logger."""
    trough = np.searchsorted(t, b.spike["trough"][0])
    end = np.searchsorted(t, b.right)
    cases = []

    def residual(p, base, x, y):
        a, tau, offset = p
        return base + offset - a * np.exp(-(x - x[0]) / tau) - y

    for skip in (1, 2, 3, 0):
        for trim in (0, 4):
            s = slice(trough + skip, end + 1 - trim)
            x, y = t[s], h[s]
            base = TRIGGER - down * (x - b.trigger)

            fit = least_squares(
                residual,
                [55, 0.15, -6],
                args=(base, x, y),
                bounds=([0, 0.001, -20], [100, 1, 20]),
            )
            if not fit.success:
                raise ValueError("Pulse recovery fit failed")
            cases.append(
                dict(
                    start_s=x[0],
                    end_s=x[-1],
                    n=len(x),
                    includes_trough=skip == 0,
                    amplitude_m=fit.x[0],
                    tau_s=fit.x[1],
                    offset_m=fit.x[2],
                    rmse_m=rmse(fit.fun),
                )
            )
    return cases


def pulse_limit(t, h, start, end, stride=1):
    """Conditional lag bound if the input never overshoots the trigger height."""
    take = (t >= start) & (t <= end)
    x, y = t[take], h[take]
    ups = np.flatnonzero(y[stride:] > y[:-stride])
    dt = x[ups + stride] - x[ups]
    # The fastest permitted rebound is a step to a constant TRIGGER.
    tau = dt / np.log((TRIGGER - y[ups]) / (TRIGGER - y[ups + stride]))
    k = int(np.argmin(tau))
    i = ups[k]
    return dict(
        start_s=x[i],
        end_s=x[i + stride],
        from_m=y[i],
        to_m=y[i + stride],
        assumed_ceiling_m=TRIGGER,
        max_lag_s=tau[k],
    )


def durations(points):
    return {f"{a}-{b}": duration(points, a, b) for a, b in SPANS}


@dataclass(frozen=True)
class Case:
    down_m_s: float
    taut_s: float
    fill_s: float
    wind_up_m_s: float = 0.0
    lag_s: float = 0.0
    offset_m: float = 0.0

    def __post_init__(self):
        if (
            not all(map(math.isfinite, vars(self).values()))
            or self.down_m_s <= 0
            or min(self.taut_s, self.fill_s, self.lag_s) < 0
        ):
            raise ValueError("Invalid descent state or timing")

    def initial(self, east, north):
        # At constant downward speed and steady lag the indication is above
        # the true altitude. Anchor the *indicated* crossing only once.
        reading = TRIGGER + self.offset_m
        return [
            reading - self.lag_s * self.down_m_s,
            self.down_m_s,
            east,
            north,
            reading,
        ]


class Replay:
    def __init__(self):
        b = self.b = Comparison()
        self.t, self.z, self.channels = raven()
        self.observed = crossings(self.t, self.z, (TRIGGER, *LEVELS))
        self.measured = durations(self.observed)
        self.clock = b.t - b.trigger
        self.training = b.valid & (b.upper | b.lower)
        self.windows = {
            k: pre_slope(self.t, self.z, b.trigger, k) for k in (2, 3, 4, 5, 6, 8, 10)
        }
        self.speed = self.windows[5]["down_m_s"]
        self.pulse = rebound_scales(self.t, self.z, b, self.speed)
        self.lag = self.pulse[0]["tau_s"]
        self.bounds = [
            pulse_limit(self.t, self.z, b.spike["trough"][0], b.right, n)
            for n in (1, 2, 3)
        ]
        with netcdf_file(SOURCES / WEATHER, mmap=False) as f:
            self.fields = sorted(f.variables)
        if "w" in self.fields or not {"u", "v"}.issubset(self.fields):
            raise ValueError("Revisit wind assumptions for changed weather inputs")

        self.model = build_models(b.base)
        launch, wind = b.base["launch"], b.base["wind"]
        if (
            launch["variable_gravity"]
            or wind["gust_enabled"]
            or wind["mode"] != "table"
        ):
            raise ValueError("Expected constant gravity and static wind table")
        self.elevation = launch["altitude_m"]
        samples = integrate_flight(b.base, b.motor)["samples"]
        times = [s["time_s"] for s in samples]

        def at_trigger(key):
            return float(np.interp(b.model_trigger, times, [s[key] for s in samples]))

        self.east = at_trigger("velocity_east_m_s")
        self.north = at_trigger("velocity_north_m_s")
        self.native_down = -at_trigger("velocity_m_s")
        self.mass = at_trigger("mass_kg")
        self.body = (
            at_trigger("cd_body") * math.pi * b.base["body"]["diameter_m"] ** 2 / 4
        )
        drogue, self.main = RecoverySystem(b.base["recovery"]).chutes
        self.drogue = drogue.area_m2 * drogue.drag_coefficient
        self.total_main = self.main.area_m2 * self.main.drag_coefficient
        self.nominal = Case(self.speed, b.original.taut_s, b.original.fill_s)

    def balanced_wind(self):
        """Equivalent updraft IF the drogue were in vertical equilibrium."""
        we, wn, _ = self.model.wind.velocity(0, (0, 0, TRIGGER))
        horiz2 = (self.east - we) ** 2 + (self.north - wn) ** 2
        rho = self.model.atmosphere.at(TRIGGER + self.elevation).density
        coeff = 0.5 * rho * (self.drogue + self.body) / self.mass
        relative = brentq(lambda r: coeff * r * math.sqrt(horiz2 + r * r) - G0, 0, 80)
        return relative - self.speed

    def trace(self, case, q, *, state=None, freeze=False):
        """Continue from the indicated trigger or from a saved five-component state."""
        q = np.asarray(q)
        if (
            q.ndim != 1
            or len(q) < 2
            or not np.all(np.isfinite(q))
            or not (np.diff(q) > 0).all()
        ):
            raise ValueError("Expected ordered time offsets")
        law = self.b.opening(case.taut_s, case.fill_s)
        main = replace(self.main, inflation_time_s=law.fill_s)
        if state is None:
            if q[0] != 0:
                raise ValueError("A fresh replay must start at the trigger")
            state = case.initial(self.east, self.north)
        result = np.empty((len(q), 5))
        result[0] = state
        t0 = q[0]
        # Use separate spans at the deployment boundaries, including T = 0.
        ends = sorted(
            {x for x in (law.taut_s, law.taut_s + law.fill_s) if t0 < x < q[-1]}
        )

        def rhs(y, time, before):
            z, down, east, north, indicated = y
            rho = self.model.atmosphere.at(self.elevation + z).density
            when = q[0] if freeze else time
            frac = 0 if before else main.fraction(when - law.taut_s)
            area = self.body + self.drogue + self.total_main * frac
            we, wn, _ = self.model.wind.velocity(time, (0, 0, z))
            # Down is positive for ground speed, up positive for wind.
            d, e, n = down + case.wind_up_m_s, east - we, north - wn
            drag = 0.5 * rho * area * math.sqrt(d * d + e * e + n * n) / self.mass
            sensor = (z - indicated) / case.lag_s if case.lag_s else -down
            return [-down, G0 - drag * d, -drag * e, -drag * n, sensor]

        for end in [*ends, q[-1]]:
            before = t0 < law.taut_s

            inside = (q > t0) & (q <= end)
            grid = np.r_[t0, q[inside & (q < end)], end]
            segment, info = odeint(
                rhs,
                state,
                grid,
                args=(before,),
                atol=1e-9,
                rtol=3e-10,
                mxstep=5000,
                full_output=True,
            )
            if (
                info["message"] != "Integration successful."
                or not np.isfinite(segment).all()
            ):
                raise ValueError("Invalid continuation")
            result[inside] = segment[1 : 1 + int(inside.sum())]
            t0, state = end, segment[-1]
        return result

    def fit(self, case, free=("fill_s",), *, exclude_through=None):
        b = self.b
        take = self.training.copy()
        if exclude_through is not None:
            take &= (b.t <= b.left) | (b.t > exclude_through)
        q = np.r_[0.0, self.clock[take]]
        y = b.z[take]
        # Min, max and two initial guesses, all on the Raven clock.
        config = {
            "fill_s": (0, 20, 5, 14),
            "taut_s": (b.eject, 4, 2.6, 0.85),
            "wind_up_m_s": (-3, 3, -1.6, 0.8),
            "lag_s": (0, 1.5, 0.8, 0.12),
        }
        low, high, *starts = np.array([config[key] for key in free]).T

        def build(x):
            return replace(case, **dict(zip(free, x, strict=True)))

        def objective(x):
            return self.trace(build(x), q)[1:, 4] - y

        solutions = [
            least_squares(
                objective,
                x,
                bounds=(low, high),
                loss="soft_l1",
                f_scale=1,
                diff_step=1e-4,
                ftol=1e-8,
                xtol=1e-6,
            )
            for x in starts
        ]
        if not all(s.success for s in solutions):
            raise ValueError(("Unresolved fit", free))
        best = min(solutions, key=lambda s: s.cost)
        return build(best.x), dict(
            free=free,
            n=len(y),
            last_s=b.t[take][-1],
            costs=[s.cost for s in solutions],
            cost=best.cost,
            active_bounds=best.active_mask.tolist(),
        )

    def score(self, case):
        b = self.b
        grid_y = self.trace(case, GRID)
        times = crossings(GRID, grid_y[:, 4], LEVELS)
        # For the intercept stress test this is still the original time origin.
        times[TRIGGER] = [0.0]
        pred = durations(times)
        readings = self.trace(case, np.r_[0, self.clock])[1:]
        err = readings[:, 4] - b.z
        taut = case.taut_s
        main = replace(self.main, inflation_time_s=case.fill_s)
        row = dict(
            parameters=asdict(case),
            initial_agl_m=grid_y[0, 0],
            predicted_s=pred,
            residual_s={k: value - self.measured[k] for k, value in pred.items()},
            height_rmse_m=rmse(err[self.training]),
            indicated_crossings_s={k: b.trigger + single(times, k) for k in LEVELS},
            fraction_at_indicated_crossing={
                k: main.fraction(single(times, k) - taut) for k in (80, 50, 40, 25)
            },
        )
        return row, readings

    def diagnose(self, case, row):
        """Post-hoc only. Start at the predicted 50 m state without changing velocity."""
        start = row["indicated_crossings_s"][50] - self.b.trigger
        state = self.trace(case, [0, start])[-1]
        measured = self.measured["50-40"]
        q = start + np.arange(0, 7.01, 0.01)

        def end_error(w):
            changed = replace(case, wind_up_m_s=w)
            return (
                self.trace(changed, [start, start + measured], state=state)[-1, 4] - 40
            )

        local = brentq(end_error, -6, 0)
        changed = replace(case, wind_up_m_s=local)
        windy = self.trace(changed, q, state=state)
        frozen = self.trace(case, q, state=state, freeze=True)
        wind_times = crossings(q, windy[:, 4], [40, 25])
        frozen_end = single(crossings(q, frozen[:, 4], [40]), 40)
        return dict(
            ground_down_at_50_m_s=state[1],
            indication_gap_after_observed_duration_m=end_error(case.wind_up_m_s),
            frozen_fraction_50_40_error_s=frozen_end - start - measured,
            local_wind_up_m_s=local,
            local_wind_50_40_error_s=single(wind_times, 40) - start - measured,
            sustained_local_wind_40_25_error_s=duration(wind_times, 40, 25)
            - self.measured["40-25"],
        )


def raw_tail(r):
    t, h = r.t, r.z
    at = {k: single(r.observed, k) for k in LEVELS}
    slopes = {}
    for a, b in [(60, 40), (50, 45), (45, 40), (50, 40), (40, 25)]:
        mask = (t >= at[a]) & (t <= at[b])
        line = np.polyfit(t[mask], h[mask], 1)
        slopes[f"{a}-{b}"] = dict(
            n=int(mask.sum()),
            mean_down_m_s=(a - b) / (at[b] - at[a]),
            ols_down_m_s=-line[0],
            rmse_m=rmse(np.polyval(line, t[mask]) - h[mask]),
        )
    turns = {
        f"{a}-{b}": broken_line(t, h, at[a], at[b], (r.b.left, r.b.right), [74])
        for a, b in ((60, 25), (55, 25), (60, 30), (55, 30))
    }
    edges = {}
    for level in (50, 45, 40):
        i = np.searchsorted(t, at[level])
        edges[level] = t[i - 1 : i + 1].tolist()
    zero = float(np.median(h[t >= t[-1] - 2]))
    shifts = []
    for delta in (zero, -1, 0, 1, -zero):
        adjusted = crossings(t, h + delta, [50, 40])
        shifts.append(dict(added_m=delta, duration_s=duration(adjusted, 50, 40)))
    return dict(
        slope_windows=slopes,
        breaks=turns,
        brackets_s=edges,
        bracket_duration_s=[edges[40][0] - edges[50][1], edges[40][1] - edges[50][0]],
        last_2s_median_m=zero,
        zero_sensitivity=shifts,
    )


def run(path):
    r = Replay()
    b = r.b
    models, curves, cases = {}, {}, {}

    def record(name, case, free=("fill_s",), *, exclude_through=None):
        fit = None
        if free:
            case, fit = r.fit(case, free, exclude_through=exclude_through)
        row, curves[name] = r.score(case)
        cases[name] = case
        if fit:
            row["fit"] = fit
        models[name] = row
        return name

    # Re-fit the previous full-flight baseline, then independently continue it.
    previous, _ = b.fit("ramp")
    native, _ = b.score(previous)
    old = Case(r.native_down, previous.taut_s, previous.fill_s)
    record("previous", old, ())
    check = {
        k: v - native["durations_s"][k]
        for k, v in models["previous"]["predicted_s"].items()
        if k in native["durations_s"]
    }
    if max(map(abs, check.values())) > 1e-4:
        raise ValueError("Recheck continuation against native kernel")
    reference = r.nominal
    record("speed", reference)
    pulse = replace(reference, lag_s=r.lag)
    record("pulse_lag", pulse)
    record("wind_free", reference, ("fill_s", "wind_up_m_s"))
    record("lag_free", reference, ("fill_s", "lag_s"))
    record("wind_lag_free", reference, ("fill_s", "wind_up_m_s", "lag_s"))
    record("pulse_wind_free", pulse, ("fill_s", "wind_up_m_s"))
    record("lag_limit", replace(reference, lag_s=r.bounds[0]["max_lag_s"]))
    record("taut_free", reference, ("taut_s", "fill_s"))
    record("taut_free_pulse", pulse, ("taut_s", "fill_s"))
    record("balanced_wind", replace(reference, wind_up_m_s=r.balanced_wind()))
    record("intercept", replace(reference, offset_m=r.windows[5]["offset_m"]))
    record("extended_mask", pulse, exclude_through=67.0)
    scans = dict(
        wind=[
            "speed"
            if w == 0
            else record(f"wind_{w:g}", replace(reference, wind_up_m_s=w))
            for w in WIND_SCAN
        ],
        lag=[
            "speed"
            if tau == 0
            else record(f"lag_{tau:g}", replace(reference, lag_s=tau))
            for tau in LAG_SCAN
        ],
        speed=[
            "speed"
            if k == 5
            else record(f"speed_{k}", replace(reference, down_m_s=v["down_m_s"]))
            for k, v in r.windows.items()
        ],
        pulse_range=[
            record(
                f"pulse_{key}",
                replace(
                    reference,
                    lag_s=func(p["tau_s"] for p in r.pulse if not p["includes_trough"]),
                ),
            )
            for key, func in (("min", min), ("max", max))
        ],
    )
    # Can a short inflation be hidden in the line payout, wind or sensor lag?
    for seconds in (0, 2, 4):
        short = replace(reference, fill_s=seconds)
        record(f"short_{seconds}", short, ("taut_s",))
        record(f"short_{seconds}_pulse", replace(short, lag_s=r.lag), ("taut_s",))
        record(f"short_{seconds}_wind", short, ("taut_s", "wind_up_m_s"))
        record(f"short_{seconds}_lag", short, ("taut_s", "lag_s"))
        record(f"short_{seconds}_both", short, ("taut_s", "wind_up_m_s", "lag_s"))
        record(
            f"short_{seconds}_pulse_wind",
            replace(short, lag_s=r.lag),
            ("taut_s", "wind_up_m_s"),
        )

    tail = raw_tail(r)
    tail["counterfactuals"] = {
        name: r.diagnose(cases[name], models[name])
        for name in ("previous", "speed", "pulse_lag")
    }
    data = dict(
        sources=b.sources,
        weather_variables=r.fields,
        measured_vertical_wind_m_s=None,
        calibrated_lag_s=None,
        measured_fill_s=None,
        channels=r.channels,
        trigger_s=b.trigger,
        eject_proxy_s=b.trigger + b.eject,
        excluded_after_through_s=[b.left, b.right],
        fit_samples=int(r.training.sum()),
        observed_s=r.observed,
        measured_s=r.measured,
        pretrigger=r.windows,
        pulse_fits=r.pulse,
        conditional_lag_limits=r.bounds,
        inputs=dict(
            mass_kg=r.mass,
            elevation_m=r.elevation,
            native_down_m_s=r.native_down,
            east_m_s=r.east,
            north_m_s=r.north,
            area_m2=dict(body=r.body, drogue=r.drogue, main=r.total_main),
        ),
        native_comparison_s=check,
        scans=scans,
        models=models,
        tail=tail,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json(path.with_suffix(".json"), data)
    selected = list(
        dict.fromkeys(
            [
                "previous",
                "speed",
                "pulse_lag",
                "wind_free",
                "lag_free",
                "wind_lag_free",
                "pulse_wind_free",
                "taut_free",
                "taut_free_pulse",
                "short_4_both",
                "short_4_pulse_wind",
                "short_2_lag",
                "short_0",
                *scans["wind"],
                *scans["lag"],
            ]
        )
    )
    with path.with_suffix(".csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(
            [
                "raven_s",
                "raven_agl_m",
                "subset",
                *[k + "_m" for k in selected],
                "pulse_lag_true_m",
                "pulse_lag_down_m_s",
            ]
        )
        for i, time in enumerate(b.t):
            if time > single(r.observed, 25):
                break
            subset = (
                "pulse" if not b.valid[i] else "fit" if r.training[i] else "held_out"
            )
            writer.writerow(
                [
                    time,
                    b.z[i],
                    subset,
                    *[f"{curves[k][i, 4]:.8f}" for k in selected],
                    f"{curves['pulse_lag'][i, 0]:.8f}",
                    f"{curves['pulse_lag'][i, 1]:.8f}",
                ]
            )
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stem", type=Path)
    run(parser.parse_args().stem)
