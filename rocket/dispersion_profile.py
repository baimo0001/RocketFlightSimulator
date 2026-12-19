"""Optional spatially correlated residuals around the measured or analytic wind."""

import math

import numpy as np

from .models import build_models
from .project import ProjectError


def profile_trial(project, environment, index):
    config = project.get("montecarlo") or {}
    sigma = config.get("profile_sigma_m_s", 0.0)
    if not sigma:
        return project, environment
    length = config["profile_length_m"]
    # Reproduce the existing speed/direction mapping once. Add temporal gusts
    # only in the subsequent integration, never in the sampled height table.
    wind = dict(project["wind"], gust_enabled=False)
    provider = build_models(dict(project, wind=wind), dict(environment, gust_sigma_m_s=0.0)).wind
    heights = sorted(
        {
            0.0,
            1.0,
            2.0,
            5.0,
            10.0,
            20.0,
            50.0,
            75.0,
            100.0,
            150.0,
            200.0,
            250.0,
            300.0,
            400.0,
            500.0,
            750.0,
            1000.0,
            1500.0,
            2000.0,
            3000.0,
            5000.0,
            10000.0,
            20000.0,
            wind["reference_height_m"],
            *(row[0] for row in wind["table"]),
        }
    )
    rng = np.random.default_rng(np.random.SeedSequence([config["seed"], index, 1907]))
    residual = rng.normal(0.0, sigma, 2)
    table = []
    for i, height in enumerate(heights):
        if i:
            delta = (height - heights[i - 1]) / length
            residual = math.exp(-delta) * residual + sigma * math.sqrt(
                -math.expm1(-2 * delta)
            ) * rng.normal(size=2)
        east, north, _ = provider.velocity(0.0, (0.0, 0.0, height))
        row = [height, east + float(residual[0]), north + float(residual[1])]
        if max(map(abs, row[1:])) > 100.0:
            raise ProjectError("抽样后的高空风超出模型范围")
        table.append(row)
    applied = dict(environment)
    for key in ("wind_east_m_s", "wind_north_m_s", "wind_shear_exponent"):
        applied.pop(key, None)
    return dict(project, wind=dict(project["wind"], mode="table", table=table)), applied
