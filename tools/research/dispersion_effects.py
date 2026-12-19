"""Offline Jansen sensitivity indices or defensive importance sampling for a circular zone."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path

import numpy as np
from scipy.special import ndtr
from scipy.stats import qmc

from rocket.dispersion import _sample_rows, draw_parameter, merged_parameters, project_config
from rocket.dispersion_profile import profile_trial
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.numerics import with_preset
from rocket.project import load_project, validate_project

OUTPUTS = ("east_m", "north_m", "radius_m")


def design(project, config):
    specs = merged_parameters(config)
    names = [s["name"] for s in specs if s["sigma"] > 0]
    if project["wind"]["gust_enabled"] or any(
        s["name"] == "gust_fraction" and (s["mean"] or s["sigma"]) for s in specs
    ):
        names.append("gust_seed")
    if config["damping_uncertainty"]:
        names.append("aero_damping")
    if config["profile_sigma_m_s"]:
        names.append("profile_seed")
    if not names:
        raise ValueError("At least one uncertain input is required")
    return specs, names


def environments(u, specs, names):
    n = len(u)
    units = dict(zip(names, u.T, strict=True))
    columns = {s["name"]: draw_parameter(s, None, n, unit=units.get(s["name"])) for s in specs}
    gust = (units.get("gust_seed", np.zeros(n)) * 2**32).astype(np.uint32)
    laws = (units["aero_damping"] >= 0.5).astype(int) if "aero_damping" in units else None
    profile = (units.get("profile_seed", np.zeros(n)) * 2**32).astype(np.uint32)
    for seed, env in zip(profile, _sample_rows(columns, gust, laws), strict=True):
        yield int(seed), env


def jansen(evaluate, names, n, seed):
    if n < 2 or n & (n - 1):
        raise ValueError("Base size must be a power of two")
    draws = qmc.Sobol(2 * len(names), scramble=True, seed=seed).random_base2(n.bit_length() - 1)
    a, b = np.hsplit(draws, 2)
    ya, yb = evaluate(a), evaluate(b)
    variance = np.var(np.vstack((ya, yb)), axis=0, ddof=1)
    indices = {}
    for i, name in enumerate(names):
        ab = a.copy()
        ab[:, i] = b[:, i]
        mixed = evaluate(ab)
        total = np.mean((ya - mixed) ** 2, axis=0)
        first = np.mean((yb - mixed) ** 2, axis=0)
        indices[name] = {
            key: dict(first=1.0 - f / (2.0 * v), total=t / (2.0 * v)) if v > 0 else None
            for key, v, f, t in zip(OUTPUTS, variance, first, total, strict=True)
        }
    return dict(indices=indices, evaluations=(len(names) + 2) * n)


def importance(evaluate, names, n, seed, shifts, zone):
    if n < 2 or not shifts or not set(shifts) <= set(names):
        raise ValueError("Specify at least one shift on an uncertain input and at least two samples")
    delta = np.array([shifts.get(key, 0.0) for key in names], float)
    if not np.all(np.isfinite(delta)) or not 0 < np.linalg.norm(delta) <= 6.0:
        raise ValueError("Use a finite, nonzero shift of at most six latent standard deviations")
    rng = np.random.default_rng(seed)
    z = rng.normal(size=(n, len(delta)))
    # Equal mixture of the original distribution and a shifted normal in latent coordinates.
    z += (rng.random((n, 1)) < 0.5) * delta
    weights = np.exp(np.log(2.0) - np.logaddexp(0.0, z @ delta - 0.5 * (delta @ delta)))
    samples = evaluate(ndtr(z))
    center = np.array([zone["east_m"], zone["north_m"]])
    hits = np.linalg.norm(samples[:, :2] - center, axis=1) <= zone["radius_m"]
    weighted = weights * hits
    return dict(
        evaluations=n,
        shifts=shifts,
        zone=zone,
        proposal_hits=int(hits.sum()),
        probability=float(weighted.mean()),
        mean_weight=float(weights.mean()),
        effective_size=float(weights.sum() ** 2 / (weights @ weights)),
        standard_error=float(weighted.std(ddof=1) / np.sqrt(n)) if hits.any() else None,
    )


def initialize(p, fixed):
    global _project, _motor, _fixed
    _project, _motor, _fixed = p, build_motor(p), fixed


def trial(item):
    index, env = item
    project, applied = profile_trial(_project, env, index)
    f = integrate_flight(
        project, _motor, dict(applied, fixed_mesh=_fixed, skip_risk=True), retain_samples=False
    )
    if f["status"] != "landed" or not np.isfinite([f["east_m"], f["north_m"]]).all():
        raise ValueError("Incomplete numerical landing. Do not silently discard paired rows.")
    return f["east_m"], f["north_m"], np.hypot(f["east_m"], f["north_m"])


def run(args):
    p = load_project(args.project)
    cfg = json.loads(args.config.read_text(encoding="utf-8-sig")) if args.config else None
    config = project_config(p, cfg)
    if config["compare_models"] or p["attitude"]["physics"] == "legacy16":
        raise ValueError("Use standard or compatibility physics without model comparison")
    p = with_preset(p, config["numerical_preset"])
    p["attitude"]["mode"] = config["attitude_mode"]
    p["montecarlo"] = config
    validate_project(p)
    specs, names = design(p, config)
    with ProcessPoolExecutor(args.workers, initializer=initialize, initargs=(p, args.fixed)) as pool:

        def evaluate(u):
            items = environments(u, specs, names)
            return np.array(
                list(pool.map(trial, items, chunksize=max(1, min(16, len(u) // args.workers))))
            )

        if args.shifts:
            if not 0 <= args.zone < len(config["risk_zones"]):
                raise ValueError("Select a risk zone by its zero-based index")
            results = importance(
                evaluate,
                names,
                args.n,
                args.seed,
                json.loads(args.shifts),
                config["risk_zones"][args.zone],
            )
        else:
            results = jansen(evaluate, names, args.n, args.seed)
    return dict(
        seed=args.seed,
        n=args.n,
        fixed=args.fixed,
        inputs=specs,
        population="all numerical landings",
        **results,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--n", type=int, default=1024)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--seed", type=int, default=12345)
    parser.add_argument("--fixed", action="store_true")
    parser.add_argument(
        "--shifts", help="JSON object of mean shifts in latent standard-normal coordinates"
    )
    parser.add_argument("--zone", type=int, default=0)
    args = parser.parse_args()
    args.output.write_text(
        json.dumps(run(args), allow_nan=False, ensure_ascii=False, indent=2), encoding="utf-8"
    )
