"""Study mean-wind ramps in a temporary build of the frozen model only."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import io
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

import numpy as np

from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.numerics import with_preset
from rocket.wind import ProfileWind
from tools.ci.fixed_gust import INDICES, project
from tools.research.mesh_shooting import inputs
from tools.research.review21 import BASE, DATA, read, save, start
from tools.rules_dataset import digest
from tools.verify_diagnostics import snapshot
from tools.verify_fixed import fixed_project

HEIGHTS = (0.0, 0.1, 0.3)
CASES = [*range(120), *INDICES]
DETAIL = (35, 98, 304007)


def build(root):
    raw = subprocess.check_output(
        ["git", "archive", "--format=zip", BASE, "rocket", "tools"]
    )
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        archive.extractall(root)
    for name in ("review21.py", "wind_ramp.py"):
        shutil.copy(Path(__file__).with_name(name), root / "tools/research")

    def replace(name, key, replacement):
        path = root / "rocket" / name
        src = path.read_text()
        if src.count(key) != 1:
            raise ValueError("Wind source mismatch")
        path.write_text(src.replace(key, replacement))

    replace(
        "wind.py",
        "            east, north = self.east*factor, self.north*factor",
        """            if self.exponent > 0 and height < self.ramp:
                factor = (self.ramp/self.reference_height)**self.exponent * (height/self.ramp)
            east, north = self.east*factor, self.north*factor""",
    )
    replace(
        "_providers.pxi", "reference, exponent, step", "reference, exponent, step, ramp"
    )
    replace(
        "_providers.pxi",
        "self.step = wind.step",
        "self.step = wind.step\n            self.ramp = wind.ramp",
    )
    replace(
        "_providers.pxi",
        "            east[0],north[0] = self.east*u,self.north*u",
        """            if self.exponent>0. and h<self.ramp:
                u=pow(self.ramp/self.reference,self.exponent)*(h/self.ramp)
            east[0],north[0] = self.east*u,self.north*u""",
    )
    subprocess.run(
        [sys.executable, "tools/build_native.py", "build_ext", "--inplace"],
        cwd=root,
        check=True,
    )


def case(i):
    if i == 304007:
        p, motor, env, _ = inputs(i)
    else:
        p = fixed_project(i) if i < 120 else project(i)
        motor, env = build_motor(p), {}
    row = dict(
        index=i,
        project_hash=digest(p),
        wind=p["wind"]["mode"],
        rail=p["launch"]["rail_length_m"],
        runs=[],
    )
    for h in HEIGHTS:
        ProfileWind.ramp = h
        for name in ("fast", "fixed"):
            if i == 304007 and name == "fast":
                continue
            method = "LSODA" if name == "fast" else "fixed-DOP853"
            q = with_preset(
                dict(p, solver=dict(p["solver"], method="LSODA", atol=1e-9)), name
            )
            for refine in (1, 2, 4, 8) if name == "fixed" and i in DETAIL else (1,):
                f = integrate_flight(
                    q,
                    motor,
                    dict(env, skip_risk=True, mesh_refine=refine),
                    retain_samples=False,
                )
                r = snapshot(f)
                if r["solver_id"] != method or r["calc_path"] != "compiled":
                    raise ValueError((i, method, r["solver_id"]))
                row["runs"].append(
                    dict(
                        h=h,
                        name=name,
                        refine=refine,
                        xy=r["xy"],
                        status=r["status"],
                        events=r["events"],
                        decisions=r["decisions"],
                        flags=r["flags"],
                        nodes=f["friction_nodes"],
                    )
                )
    return row


def collect(output, workers):
    meta = start()
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        build(root)
        path = root / "data.json"
        subprocess.run(
            [
                sys.executable,
                "-m",
                "tools.research.wind_ramp",
                "--inside",
                str(path),
                "--workers",
                str(workers),
            ],
            cwd=root,
            check=True,
            env=dict(os.environ, PYTHONPATH=""),
        )
        rows = json.loads(path.read_bytes())
    save(output, meta, rows)


def run_at(row, h, name, refine=1):
    (match,) = [
        r for r in row["runs"] if (r["h"], r["name"], r["refine"]) == (h, name, refine)
    ]
    return match


def by_rail(rows):
    """Post-hoc split to expose the zero-length rail tail."""
    groups = []
    for h in HEIGHTS[1:]:
        for name in ("fast", "fixed"):
            for guide in (False, True):
                shifts = []
                changed = []
                for row in rows[:420]:
                    if row["wind"] != "power" or bool(row["rail"]) != guide:
                        continue
                    a, b = (run_at(row, v, name) for v in (0, h))
                    if a["xy"] is not None and b["xy"] is not None:
                        shifts.append(1000 * math.dist(a["xy"], b["xy"]))
                    for field in ("flags", "decisions"):
                        for key, value in a[field].items():
                            if b[field][key] != value:
                                changed.append(
                                    [row["index"], key, value, b[field][key]]
                                )
                groups.append(
                    dict(
                        h=h,
                        solver=name,
                        guide=guide,
                        count=len(shifts),
                        changed=changed,
                        mm=np.percentile(shifts, [0, 50, 95, 100]).tolist(),
                    )
                )
    return groups


def summarize(rows):
    if [r["index"] for r in rows] != [*CASES, 304007]:
        raise ValueError("Missing or disordered cohort")
    for row in rows:
        i = row["index"]
        p = fixed_project(i) if i < 120 else project(i)
        if (
            row["project_hash"] != digest(p)
            or row["rail"] != p["launch"]["rail_length_m"]
            or row["wind"] != p["wind"]["mode"]
        ):
            raise ValueError("Archived input mismatch")
    results = []
    for cohort in (rows[:120], rows[120:420]):
        for name in ("fast", "fixed"):
            for h in HEIGHTS[1:]:
                shifts, failures, changes = {}, [], []
                for row in cohort:
                    a, b = (run_at(row, v, name) for v in (0, h))
                    i = row["index"]
                    if row["wind"] == "constant" and dict(a, h=h) != b:
                        raise ValueError(("Constant wind drift", i))
                    if (
                        a["status"] != "landed"
                        or b["status"] != "landed"
                        or a["events"] != b["events"]
                    ):
                        failures.append(i)
                    else:
                        shifts[i] = 1000 * math.dist(a["xy"], b["xy"])
                    if (a["decisions"], a["flags"]) != (b["decisions"], b["flags"]):
                        changes.append(i)
                power = [
                    shifts[r["index"]]
                    for r in cohort
                    if r["wind"] == "power" and r["index"] in shifts
                ]
                results.append(
                    dict(
                        count=len(cohort),
                        solver=name,
                        h=h,
                        failures=failures,
                        changed=changes,
                        all_mm=np.percentile(
                            list(shifts.values()), [50, 95, 100]
                        ).tolist(),
                        power_mm=np.percentile(power, [50, 95, 100]).tolist(),
                        power_count=len(power),
                        worst=max(shifts, key=shifts.get),
                    )
                )
    details = []
    for row in rows:
        if row["index"] in DETAIL:
            for h in HEIGHTS:
                runs = [run_at(row, h, "fixed", r) for r in (1, 2, 4, 8)]
                details.append(
                    dict(
                        index=row["index"],
                        h=h,
                        adjacent_mm=[
                            1000 * math.dist(a["xy"], b["xy"])
                            for a, b in zip(runs[:-1], runs[1:], strict=True)
                        ],
                        nodes=[r["nodes"] for r in runs],
                    )
                )
    return dict(groups=results, detail=details, rail=by_rail(rows))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, default=DATA / "wind.json.gz")
    cli.add_argument("--inside", type=Path, help=argparse.SUPPRESS)
    cli.add_argument("--workers", type=int, default=4)
    cli.add_argument("--run", action="store_true")
    args = cli.parse_args()
    if args.inside:
        if "self.ramp" not in Path("rocket/wind.py").read_text():
            raise RuntimeError("Expected temporary wind build")
        with ProcessPoolExecutor(args.workers) as pool:
            data = []
            for row in pool.map(case, [*CASES, 304007]):
                data.append(row)
                if len(data) % 40 == 0:
                    print(len(data), flush=True)
        args.inside.write_text(json.dumps(data, allow_nan=False))
    else:
        if args.run:
            collect(args.output, args.workers)
        for section in summarize(read(args.output)).values():
            for item in section:
                print(item)
