"""Research-only, single-flight inference from aligned T2 heights and explicit priors."""

import argparse
import json
import math
from pathlib import Path

import numpy as np
from scipy.optimize import least_squares

from rocket.flight_card import read_card
from rocket.kernel import integrate_flight
from rocket.mass import MassModel
from rocket.motor import build_motor
from rocket.project import ProjectError, load_project, validate_project

NAMES = ("k", "thrust_factor", "mass_bias_kg")


def residual_model(project, card, priors, fixed=False):
    if card["tier"] != "T2" or card.get("role") == "validation":
        raise ValueError("Require a T2 calibration record. Keep validation flights separate.")
    if card["motor"] != priors["motor"] or project["attitude"]["physics"] != "standard":
        raise ValueError("Check motor identifier and use the standard physics model")
    table = []
    for row in card["wind"]:
        angle, speed = math.radians(row["from_deg"]), row["speed_m_s"]
        table.append([row["height_m"], -speed * math.sin(angle), -speed * math.cos(angle)])
    times, observed = np.array([[s["time_s"], s["altitude_agl_m"]] for s in card["samples"]]).T
    if len(times) < 4 or times[0] < 0 or times[-1] > project["solver"]["max_time_s"]:
        raise ValueError(
            "Use at least four heights aligned to simulated ignition within the solver horizon"
        )
    p = dict(
        project,
        wind=dict(project["wind"], mode="table", table=table, gust_enabled=False),
        solver=dict(project["solver"], max_time_s=min(project["solver"]["max_time_s"], times[-1] + 0.1)),
    )
    validate_project(p)
    motor = build_motor(p)
    m0 = MassModel(p, motor).at(0).mass_kg
    batch = np.asarray(priors["batch_impulse_ns"], float)
    if batch.ndim != 1 or len(batch) < 2 or not np.all(np.isfinite(batch) & (batch > 0)):
        raise ValueError("At least two positive measured impulses from the same batch required")
    sigma = float(priors["altitude_sigma_m"])
    tau = float(priors["residual_tau_s"])
    mean = np.array(
        [priors["k_mean"], batch.mean() / motor.total_impulse_ns, card["launch_mass_kg"] - m0], float
    )
    sd = np.array(
        [priors["k_sd"], batch.std(ddof=1) / motor.total_impulse_ns, priors["scale_sd_kg"]], float
    )
    low = np.array([0.001, 0.01, -0.99 * m0])
    high = np.array([100.0, 5.0, 4 * m0])
    if (
        not np.isfinite([*mean, *sd, sigma, tau]).all()
        or sigma <= 0
        or tau < 0
        or np.any(sd <= 0)
        or np.any(mean <= low)
        or np.any(mean >= high)
    ):
        raise ValueError("Check the prior means, positive standard deviations and correlation time")
    dt = np.diff(times)
    rho = np.exp(-dt / tau) if tau else np.zeros_like(dt)
    scale = np.sqrt(-np.expm1(-2 * dt / tau)) if tau else np.ones_like(dt)

    def residual(theta):
        k, thrust, bias = theta
        env = dict(
            skip_risk=True,
            fixed_mesh=fixed,
            thrust_factor=thrust,
            cd_factor=k / p["body"]["drag_scale"],
            mass_factor=1 + bias / m0,
        )
        f = integrate_flight(p, motor, env, retain_samples=False, observation_times=times)
        if f["status"] not in ("landed", "truncated"):
            raise ProjectError(f"Forward model left the fit domain ({f['status']})")
        e = (np.asarray(f["observed_heights_m"]) - observed) / sigma
        return np.r_[e[0], (e[1:] - rho * e[:-1]) / scale]

    return residual, mean, sd, low, high


def optimize(residual, initial, lo, hi):
    # The forward ODE tolerances make machine-epsilon finite differences unreliable.
    def jac(x):
        h = np.minimum(0.002, (hi - lo) / 4)
        left, right = np.maximum(x - h, lo), np.minimum(x + h, hi)
        cols = []
        for i in range(len(x)):
            a, b = x.copy(), x.copy()
            a[i], b[i] = left[i], right[i]
            cols.append((residual(b) - residual(a)) / (right[i] - left[i]))
        return np.column_stack(cols)

    fit = least_squares(
        residual, initial, jac=jac, bounds=(lo, hi), ftol=1.0e-6, xtol=1.0e-5, max_nfev=80
    )
    if not fit.success:
        raise RuntimeError(fit.message)
    return fit


def profiles(residual, start, lo, hi, mean, sd, points):
    """Optimize the two nuisance variables without prior penalties at each grid point."""
    mle = optimize(residual, start, lo, hi)
    result = {}
    for i, name in enumerate(NAMES):
        mask = np.arange(len(start)) != i
        values = []
        for offset in np.linspace(-2.0, 2.0, points):
            fixed = np.clip(mle.x[i] + offset, lo[i], hi[i])

            def objective(z, ix=i, value=fixed):
                return residual(np.insert(z, ix, value))

            fit = optimize(objective, mle.x[mask], lo[mask], hi[mask])
            values.append(dict(value=mean[i] + fixed * sd[i], delta_chi2=2 * (fit.cost - mle.cost)))
        result[name] = values
    return dict(mle=(mean + sd * mle.x).tolist(), chi2=2 * mle.cost, profiles=result)


def random_walk(log_density, center, proposal, rng, draws, warmup):
    x = center.copy()
    density = log_density(x)
    chain = []
    accepted = 0
    for i in range(draws + warmup):
        trial = x + proposal @ rng.normal(size=len(x))
        target = log_density(trial)
        if math.log(1.0 - rng.random()) < target - density:
            x, density = trial, target
            accepted += int(i >= warmup)
        if i >= warmup:
            chain.append(x)
    return np.array(chain), accepted / draws


def infer(model, *, draws=2500, warmup=500, seed=12345, points=5):
    if draws < 4 or warmup < 0 or points < 3 or points % 2 == 0:
        raise ValueError("Need at least four draws, nonnegative warmup, and an odd profile grid >=3")
    forward, mean, sd, low, high = model
    lo, hi = (low - mean) / sd, (high - mean) / sd

    def residual(z):
        return forward(mean + sd * z)

    def posterior(z):
        return np.r_[residual(z), z]

    def log_density(z):
        if np.any(z < lo) or np.any(z > hi):
            return -np.inf
        e = posterior(z)
        return -0.5 * float(e @ e)

    fit = optimize(posterior, np.zeros_like(mean), lo, hi)
    proposal = (2.38 / math.sqrt(len(mean))) * np.linalg.cholesky(np.linalg.inv(fit.jac.T @ fit.jac))
    chains = []
    acceptance = []
    for stream in np.random.SeedSequence(seed).spawn(4):
        xs, rate = random_walk(
            log_density, fit.x, proposal, np.random.default_rng(stream), draws, warmup
        )
        chains.append(mean + sd * xs)
        acceptance.append(rate)
    chains = np.asarray(chains)
    half = draws // 2
    split = np.concatenate((chains[:, :half], chains[:, -half:]))
    within = split.var(axis=1, ddof=1).mean(axis=0)
    between = split.mean(axis=1).var(axis=0, ddof=1)
    rhat = [
        float(np.sqrt((half - 1) / half + b / w)) if w > 0 else None
        for b, w in zip(between, within, strict=True)
    ]
    report = dict(
        parameters=NAMES,
        seed=seed,
        draws_per_chain=draws,
        warmup=warmup,
        acceptance=acceptance,
        split_rhat=rhat,
        prior_mean=mean.tolist(),
        prior_sd=sd.tolist(),
        map=(mean + fit.x * sd).tolist(),
        posterior_quantiles_025_50_975=np.quantile(chains, [0.025, 0.5, 0.975], axis=(0, 1)).tolist(),
        **profiles(residual, fit.x, lo, hi, mean, sd, points),
    )
    return report, chains


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("project", "card", "priors", "output"):
        parser.add_argument(field, type=Path)
    parser.add_argument("--draws", type=int, default=2500)
    parser.add_argument("--warmup", type=int, default=500)
    parser.add_argument("--seed", type=int, default=12345)
    parser.add_argument("--points", type=int, default=5)
    parser.add_argument("--fixed", action="store_true")
    args = parser.parse_args()
    priors = json.loads(args.priors.read_text(encoding="utf-8-sig"))
    model = residual_model(load_project(args.project), read_card(args.card), priors, args.fixed)
    report, chains = infer(
        model, draws=args.draws, warmup=args.warmup, seed=args.seed, points=args.points
    )
    args.output.mkdir(exist_ok=True, parents=True)
    np.save(args.output / "chains.npy", chains, allow_pickle=False)
    (args.output / "posterior.json").write_text(
        json.dumps(dict(fixed=args.fixed, **report), indent=2, allow_nan=False)
    )
