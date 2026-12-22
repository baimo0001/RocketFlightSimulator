"""Compare time laws for NDRT 2020 at fixed drag areas, on one Raven flight."""

import argparse
import csv
from dataclasses import dataclass
import math
from pathlib import Path

import numpy as np
from scipy.optimize import brentq, least_squares

from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.numerics import with_preset
from rocket.recovery import RecoverySystem
from tools.public_flight_validation import fixture
from tools.research.descent31 import crossings
from tools.research.ndrt_recovery import duration, pulse, raven, single, source_audit
from tools.rules_dataset import write_json

TRIGGER = 167.64
LEVELS = (TRIGGER, 80, 50, 40, 25, 5)
SPANS = tuple(zip(LEVELS[:-1], LEVELS[1:], strict=True))
GRID = np.arange(0.0, 120.0, 0.01)
UPPER = "167.64-80"
LOWER = "80-50"


@dataclass(frozen=True)
class Opening:
    """Intervals from trigger to ejection, line stretch, and full drag area."""

    eject_s: float
    payout_s: float
    fill_s: float

    def __post_init__(self):
        if not all(
            math.isfinite(x) and x >= 0
            for x in (self.eject_s, self.payout_s, self.fill_s)
        ):
            raise ValueError("Expected finite, non-negative stage durations")

    @property
    def taut_s(self):
        return self.eject_s + self.payout_s

    def project(self, base):
        # No measured ejection impulse or independent pilot force. Before
        # line stretch only the body and the deployed drogue contribute.
        rec = base["recovery"]
        main = dict(rec["main"], delay_s=self.taut_s, inflation_time_s=self.fill_s)
        return dict(base, recovery=dict(rec, main=main))

    def events(self, trigger_s):
        return dict(
            eject=trigger_s + self.eject_s,
            taut=trigger_s + self.taut_s,
            full=trigger_s + self.taut_s + self.fill_s,
        )

    def phase(self, elapsed):
        if elapsed < self.eject_s:
            return "before_ejection"
        if elapsed < self.taut_s:
            return "line_payout"
        if elapsed < self.taut_s + self.fill_s:
            return "inflating"
        return "full"


def durations(points):
    return {f"{a}-{b}": duration(points, a, b) for a, b in SPANS}


def rmse(residual):
    return float(np.sqrt(np.mean(residual**2)))


class Comparison:
    def __init__(self):
        self.sources = source_audit()
        t, z, channels = raven()
        if channels["axial_samples_after_peak"]:
            raise ValueError(
                "Revisit the ejection proxy with the available acceleration data"
            )
        self.observed = crossings(t, z, LEVELS)
        self.trigger = single(self.observed, TRIGGER)
        self.measured = durations(self.observed)
        through_upper = t <= single(self.observed, 80)
        self.spike = pulse(t[through_upper], z[through_upper])
        self.left = self.spike["last_before"][0]
        self.right = self.spike["rebound"][0]
        self.eject = (self.left + self.spike["first_after"][0]) / 2 - self.trigger
        keep = (t >= self.trigger) & (t <= single(self.observed, 5))
        self.t, self.z = t[keep], z[keep]
        self.upper = self.t <= single(self.observed, 80)
        self.lower = ~self.upper & (self.t <= single(self.observed, 50))
        self.valid = (self.t <= self.left) | (self.t > self.right)

        self.base = with_preset(fixture("ndrt")[0], "fixed")
        self.motor = build_motor(self.base)
        rec = self.base["recovery"]
        main = rec["main"]
        if (
            rec["main_replace_drogue"]
            or main["deploy_altitude_m"] != TRIGGER
            or main["inflation_time_s"] != 0
            or main["delay_s"] != 1
        ):
            raise ValueError("Unexpected published recovery schedule")
        self.original = self.opening(main["delay_s"], 0.0)
        # All candidate models are identical through the simulated trigger.
        z0 = self.fly(self.original, GRID)
        self.model_trigger = single(crossings(GRID, z0, [TRIGGER]), TRIGGER)
        self.query = self.model_trigger + (self.t - self.trigger)

    def opening(self, taut, fill):
        return Opening(self.eject, float(taut) - self.eject, float(fill))

    def fly(self, law, query):
        result = integrate_flight(
            law.project(self.base),
            self.motor,
            retain_samples=False,
            observation_times=query,
        )
        if (
            result["status"] != "landed"
            or result["fixed_fallback"]
            or result["solver_id"] != "fixed-DOP853"
        ):
            raise ValueError("Expected the same native replay as the NDRT baseline")
        (event,) = (e for e in result["events"] if e["event"] == "main_deployment")
        if hasattr(self, "model_trigger") and not math.isclose(
            event["time_s"] - law.taut_s, self.model_trigger, abs_tol=1e-6
        ):
            raise ValueError("Simulation trigger moved")
        return np.asarray(result["observed_heights_m"])

    def fit(self, kind, *, upper_only=False, until=None, loss="soft_l1"):
        """Fit raw AGL at logger times. No crossing-time residuals in this fit."""
        valid = (
            self.valid if until is None else (self.t <= self.left) | (self.t > until)
        )
        mask = valid & (self.upper if upper_only else self.upper | self.lower)
        times, heights = self.query[mask], self.z[mask]
        # The one-parameter ramp keeps the original second as time to
        # line stretch. The two-parameter version releases that assumption.
        families = {
            "step": (
                lambda d: self.opening(d, 0.0),
                [self.eject],
                [4.0],
                [[1.0], [2.8]],
            ),
            "ramp": (
                lambda r: self.opening(self.original.taut_s, r),
                [0.0],
                [20.0],
                [[4.0], [14.0]],
            ),
            "free": (
                self.opening,
                [self.eject, 0.0],
                [4.0, 20.0],
                [[2.4, 3.0], [0.8, 12.0]],
            ),
        }
        build, lower, upper, starts = families[kind]

        def residual(q):
            return self.fly(build(*q), times) - heights

        solutions = [
            least_squares(
                residual,
                x,
                bounds=(lower, upper),
                loss=loss,
                f_scale=1.0,
                diff_step=1.0e-4,
                ftol=1.0e-8,
                xtol=1.0e-6,
            )
            for x in starts
        ]
        if not all(s.success for s in solutions):
            raise ValueError("Incomplete height fit")
        best = min(solutions, key=lambda s: s.cost)
        return build(*best.x), dict(
            n=int(mask.sum()),
            loss=loss,
            costs=[s.cost for s in solutions],
            active_bounds=best.active_mask.tolist(),
        )

    def timing(self, law):
        pred = self.fly(law, GRID)
        intervals = durations(crossings(GRID, pred, LEVELS))
        return np.array([intervals[k] - self.measured[k] for k in (UPPER, LOWER)])

    def match_upper(self, fill):
        # For this diagnostic only, target the 80 m crossing directly.
        delay = brentq(
            lambda d: self.timing(self.opening(d, fill))[0],
            self.eject,
            self.measured[UPPER],
            xtol=1.0e-7,
        )
        return self.opening(delay, fill)

    def score(self, law):
        # Absolute simulation times and logger times have different origins.
        # One common shift at 167.64 m, with no further shift at 80 m.
        all_z = self.fly(law, np.r_[GRID, self.query])
        grid_z, y = all_z[: len(GRID)], all_z[len(GRID) :]
        points = crossings(GRID, grid_z, LEVELS)
        predicted = durations(points)
        residual = y - self.z
        masks = {
            "upper": self.valid & self.upper,
            "lower": self.lower,
            "combined": self.valid & (self.upper | self.lower),
            "including_spike": self.upper | self.lower,
        }
        events = law.events(self.trigger)
        main = RecoverySystem(law.project(self.base)["recovery"]).chutes[-1]
        row = dict(
            stages_s=dict(
                trigger_to_eject=law.eject_s,
                eject_to_taut=law.payout_s,
                taut_to_full=law.fill_s,
                trigger_to_taut=law.taut_s,
            ),
            assumed_or_fitted_clock_s=events,
            event_model_agl_m={
                k: float(np.interp(v - self.trigger + self.model_trigger, GRID, grid_z))
                for k, v in events.items()
            },
            main_fraction_at_model_crossing={
                k: main.fraction(single(points, k) - self.model_trigger - law.taut_s)
                for k in (80, 50, 40, 25)
            },
            durations_s=predicted,
            residual_s={k: v - self.measured[k] for k, v in predicted.items()},
            height_rmse_m={k: rmse(residual[mask]) for k, mask in masks.items()},
            height_mae_m={
                k: float(np.mean(np.abs(residual[mask]))) for k, mask in masks.items()
            },
        )
        return row, y


def run(csv_path=None):
    test = Comparison()
    recovery = test.base["recovery"]
    times = test.t
    curves = {}
    models = {}

    def record(name, law, fit=None):
        row, curves[name] = test.score(law)
        if fit is not None:
            row["fit"] = fit
        models[name] = row

    record("published", test.original)
    for kind in ("step", "ramp", "free"):
        for scope in ("upper", "joint"):
            law, opts = test.fit(kind, upper_only=scope == "upper")
            record(f"{kind}_{scope}", law, opts)

    # Compare equal first-interval times for a range of inflation durations.
    # These are timing diagnostics, separate from fitting the raw curve.
    profile = []
    for fill in (0, 1, 2, 4, 6, 8, 10, 12, 14, 16):
        law = test.match_upper(fill)
        if not fill:
            record("step_match_upper", law)
        errors = test.timing(law)
        profile.append(
            dict(
                fill_s=fill,
                taut_s=law.taut_s,
                upper_residual_s=errors[0],
                lower_residual_s=errors[1],
            )
        )

    step = brentq(
        lambda d: test.timing(test.opening(d, 0))[1],
        profile[0]["taut_s"],
        4.0,
        xtol=1e-7,
    )
    record("step_match_lower", test.opening(step, 0))
    match = least_squares(
        lambda q: test.timing(test.opening(*q)),
        [1.0, 10.0],
        bounds=([test.eject, 0.0], [4.0, 20.0]),
        diff_step=1.0e-4,
    )
    if not match.success or np.max(np.abs(match.fun)) > 1.0e-5:
        raise ValueError("No joint crossing-time solution")
    record("match_both", test.opening(*match.x))

    checks = {}
    for name, options in (
        ("mask_to_67", dict(until=67.0)),
        ("ols", dict(loss="linear")),
    ):
        for kind in ("step", "ramp", "free"):
            law, info = test.fit(kind, **options)
            row, _ = test.score(law)
            checks[f"{name}_{kind}"] = dict(
                n=info["n"],
                stages_s=row["stages_s"],
                residual_s=row["residual_s"],
                height_rmse_m=row["height_rmse_m"],
            )

    if csv_path:
        ramp = models["ramp_joint"]["stages_s"]
        law = test.opening(ramp["trigger_to_taut"], ramp["taut_to_full"])
        main = RecoverySystem(law.project(test.base)["recovery"]).chutes[-1]
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        with csv_path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(
                [
                    "raven_s",
                    "from_trigger_s",
                    "raven_agl_m",
                    "subset",
                    *(k + "_m" for k in curves),
                    "ramp_joint_phase",
                    "ramp_joint_fraction",
                ]
            )
            for i, t in enumerate(times):
                tag = (
                    "upper"
                    if test.upper[i]
                    else "lower"
                    if test.lower[i]
                    else "below_50"
                )
                elapsed = t - test.trigger
                writer.writerow(
                    [
                        f"{t:.5f}",
                        f"{t - test.trigger:.8f}",
                        f"{test.z[i]:.9f}",
                        tag if test.valid[i] else "pulse",
                        *(f"{y[i]:.6f}" for y in curves.values()),
                        law.phase(elapsed),
                        f"{main.fraction(elapsed - law.taut_s):.8f}",
                    ]
                )

    return dict(
        kind="Retrospective NDRT 2020, same-flight fits. No hardware event labels.",
        sources=test.sources,
        observed_crossings_s=test.observed,
        measured_s=test.measured,
        simulated_trigger_s=test.model_trigger,
        drogue_m2=recovery["area_m2"] * recovery["drag_coefficient"],
        main_m2=recovery["main"]["area_m2"] * recovery["main"]["drag_coefficient"],
        pulse=test.spike,
        proxy_eject_clock_s=test.trigger + test.eject,
        measured_eject_s=None,
        measured_taut_s=None,
        measured_full_s=None,
        masks=dict(
            excluded_after_through_s=[test.left, test.right],
            pulse_n=int((~test.valid).sum()),
            upper_n=int((test.valid & test.upper).sum()),
            lower_n=int(test.lower.sum()),
        ),
        models=models,
        matched_upper_profile=profile,
        sensitivity=checks,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "output", type=Path, help="Stem for the JSON summary and per-sample CSV"
    )
    args = parser.parse_args()
    write_json(args.output.with_suffix(".json"), run(args.output.with_suffix(".csv")))
