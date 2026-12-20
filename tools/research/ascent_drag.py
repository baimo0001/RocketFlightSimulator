"""Post hoc 2x2 geometry-only diagnostic. No changes to released models.

Run python -m tools.research.ascent_drag > /tmp/drag.json at the repo root.
The original 23.09 JAR pinned by ex.inputs() is the reference for both
BarrowmanCalculator methods. Use the shapes of the two polynomials, without
fitting from the flight records. The helper sets CDaxial explicitly for
constant-Cd cases, which therefore retain their original measurements.
"""

from concurrent.futures import ProcessPoolExecutor
import json
import math
import os
from unittest.mock import patch
import numpy as np

from rocket.aerodynamics import GeometryDrag
from rocket.compatibility import ReferenceLoads
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from tools.research.deployment_substitution import cases, ex

BASE_LOAD = ReferenceLoads.load
BASE_DRAG = GeometryDrag.__init__


def geometry_load(self, a, cd, cg):
    # calculateAxialCD: zero endpoint slopes, peak 1.3 at 17 degrees,
    # zero value and first and second derivatives at 90 degrees.
    _, cn, pitch = BASE_LOAD(self, a, cd, cg)
    x = min(a, math.pi - a)
    if x < math.radians(17):
        u = x / math.radians(17)
        factor = 1 + 0.3 * u * u * (3 - 2 * u)
    else:
        u = (math.pi / 2 - x) / math.radians(73)
        factor = 1.3 * u**3 * (4 - 3 * u)
    return cd * (factor if a <= math.pi / 2 else -factor), cn, pitch


def body_ratio(self, project):
    # calculateFrictionCD uses (span + 0.1 mm) / maximum radius.
    # The fixtures retain the nominal diameter at their widest section.
    BASE_DRAG(self, project)
    d = project["body"]["diameter_m"]
    self.body_friction_ratio *= (1 + d / (4 * (self.length + 0.0001))) / (
        1 + d / (2 * self.length)
    )


def run_case(row):
    g, u, _, _, p, _ = row
    item = {k: u[k] for k in ("id", "apogee_m", "east_m", "north_m", "t_dep", "t_land")}
    if u["id"].endswith("_matched"):
        return item
    ex.check(
        p["body"]["drag_model"] == "geometry"
        and p["attitude"]["physics"] == "openrocket23",
        "Expected OR geometry",
    )

    def solve(body, angle):
        with (
            patch.dict(os.environ, NEBULA_PURE_PYTHON="1"),
            patch.object(GeometryDrag, "__init__", body),
            patch.object(ReferenceLoads, "load", angle),
        ):
            result = integrate_flight(
                p, build_motor(p), environment={"skip_risk": True}, retain_samples=False
            )
            ex.check(
                result["status"] == "landed" and result["calc_path"] != "compiled",
                "Recheck patched flight",
            )
            s = result["summary"]
            return dict(
                apogee_m=s["apogee_m"],
                east_m=result["east_m"],
                north_m=result["north_m"],
                t_dep=s["deployment_time_s"],
                t_land=s["flight_time_s"],
            )

    if not any(g):
        item["pure_control_m"] = solve(BASE_DRAG, BASE_LOAD)["apogee_m"]
        item["body_only_m"] = solve(body_ratio, BASE_LOAD)["apogee_m"]
        item["angle_only_m"] = solve(BASE_DRAG, geometry_load)["apogee_m"]
    item.update(solve(body_ratio, geometry_load))
    return item


def stats(values):
    a = np.abs(values)
    return dict(
        n=len(a),
        mean_m=float(a.mean()),
        median_m=float(np.median(a)),
        p95_m=float(np.percentile(a, 95)),
        max_m=float(a.max()),
    )


def summary(records):
    protocol, _, entries, _ = ex.inputs()
    refs = {e["id"]: e for e in entries}
    limits = protocol["thresholds"]
    scores = {}
    rows = cases()
    ex.check(
        len(rows) == 120 and sum(not any(r[0]) for r in rows) == 31, "Cohort changed"
    )
    geometry = []
    for app, (g, u, v, _, _p, _) in zip(records, rows, strict=True):
        ex.check(app["id"] == u["id"], "Misaligned observations")
        if app["id"].endswith("_matched"):
            ex.check(all(u[k] == x for k, x in app.items()), "Constant-Cd case changed")
        elif not any(g):
            geometry.append((app, u, v["reference"]["apogee_m"]))
    ex.check(len(geometry) == 30, "Expected 30 selected geometry rows")
    scores["geometry30"] = {
        k: stats([app[k] - z for app, _, z in geometry])
        for k in ("pure_control_m", "body_only_m", "angle_only_m", "apogee_m")
    }
    scores["geometry30"]["archived"] = stats(
        [u["apogee_m"] - z for _, u, z in geometry]
    )
    scores["geometry30"]["control_minus_archived"] = stats(
        [app["pure_control_m"] - u["apogee_m"] for app, u, _ in geometry]
    )
    for name in ("frozen", "landing_001"):
        scores[name] = {}
        for variant in ("archived", "paired"):
            table, selected = [], []
            for app, (g, u, v, _, p, _) in zip(records, rows, strict=True):
                ref = refs[u["id"]] if name == "frozen" else v
                flight = u if variant == "archived" else app
                item = dict(
                    id=u["id"], **ex.errors(flight, ref, p["wind"]["direction_deg"])
                )
                table.append(item)
                if not any(g):
                    selected.append(item)
            result = {}
            for label, subset in (("all120", table), ("plain31", selected)):
                metrics = ex.score(subset, limits)
                if label == "plain31":
                    # Only the full original cohort carries the protocol checks.
                    metrics.pop("checks")
                metrics["outside"] = [
                    r["id"]
                    for r in subset
                    if r["descent_abs_s"] >= limits["abs_duration_max_exclusive_s"]
                ]
                result[label] = metrics
            scores[name][variant] = result
    return scores


if __name__ == "__main__":
    with ProcessPoolExecutor(4) as pool:
        records = list(pool.map(run_case, cases()))
    print(
        json.dumps(
            dict(scores=summary(records), records=records), indent=2, allow_nan=False
        )
    )
