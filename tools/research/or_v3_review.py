"""Read the frozen v3 controls and replay the product descent from the actual callback."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from functools import partial
import gzip
from itertools import combinations, product
import json
import math
from pathlib import Path
from unittest.mock import patch

import numpy as np

from rocket.aerodynamics import Aerodynamics
from rocket.compatibility import ReferenceLoads
from tools.research import or_v3 as study
from tools.research.ascent_drag import body_ratio, geometry_load
from tools.research.or_v3 import DATA, DEP, STEPS, check, ex, old
from tools.rules_dataset import digest, verify_fingerprint

GRID = list(product((0.03, 0.1, 0.2, 0.3), (0, 5, 17, 30, 45, 80), (0, 200, 500)))
NAMES = (
    "body_friction",
    "fin_friction",
    "nose_pressure",
    "fin_pressure",
    "transition_pressure",
    "base",
    "cd",
    "axial",
)
LIMITS = dict(
    coefficient_max=0.001, apogee_p95_m=0.05, matched_p95_s=0.015, full_p95_s=0.05
)
COMPILED = "dc2844fc30725d8421ddb6560db833277faabf5e83bbcf3d042ea307082516da"


# The live collector checks the original and modified property bytes. Offline,
# bind both hashes to the ordered design without regenerating floating-point wind
# text on a different host. Recomputed on the acquisition machine after the
# Linux replay exposed a mismatch. No change to the acquired rows or limits.
INPUTS = {
    "seeds": "f49f298bbd8986ed06264c36291139180d34fa96eb9c6c4e65b83097e16d68d6",
    "0.005": "13ef26633b896df25adf0ec2ade0a338289777f04660c69eb746e10fadbded55",
    "0.002": "fc240ab8c872e1753d6b6175839dc68f7e86e0056be99cd5a5298bc2690eba01",
    "0.001": "887637c06b24822a1aa17073d6372e3358b97ff3e3a9208fdbe1f0b7952a7451",
}


def verify_design(entries, step, rows):
    if step == "seeds":
        by_id = {e["id"]: e for e in entries}
        jobs = [
            (
                by_id["prospective_" + name],
                f"prospective_{name}_{seed}",
                f"simulation_seed={seed}",
            )
            for name in study.COHORT
            for seed in study.SEEDS
        ]
    else:
        jobs = [(e, e["id"], "ascent_step_s=" + step) for e in entries]
    inputs = []
    for (entry, alias, arg), row in zip(jobs, rows, strict=True):
        check(
            alias == row["id"] and entry["runtime"]["checks"] == row["checks"],
            "Changed cohort",
        )
        inputs.append(
            [
                alias,
                entry["runtime"]["properties_sha256"],
                arg,
                row["properties_sha256"],
            ]
        )
    check(digest(inputs) == INPUTS[step], "Changed property, order or input")


def normalized(path):
    import hashlib

    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def load(folder, name, protocol, entries):
    raw = json.loads(gzip.decompress((folder / (name + ".json.gz")).read_bytes()))
    verify_fingerprint(raw)
    build = raw["build"]
    check(
        raw["protocol"] == study.PROTOCOL == normalized(ex.ROOT / "docs/V3_PROTOCOL.md")
        and build["helper_sha256"] == protocol["files"][ex.JAVA]
        and raw["code"] == normalized(Path(study.__file__)),
        "Control version mismatch",
    )
    seeds = name == "seeds"
    if not seeds:
        check(
            build["sources"] == study.SOURCES
            and build["compiled_inputs"]["DragGrid.java"]
            == normalized(Path(__file__).with_name("DragGrid.java")),
            "Upstream version or coefficient observer changed",
        )
    batches = raw["batches"]
    check(set(batches) == ({"seeds"} if seeds else set(STEPS)), "Incomplete control")
    for step, batch in batches.items():
        want = {
            "net.sf.openrocket.simulation." + k: "jar" if seeds else "compiled"
            for k in study.SOURCES
        }
        want.update(
            {
                "OpenRocketReference": "compiled",
                "net.sf.openrocket.aerodynamics.BarrowmanCalculator": "jar",
            }
        )
        if step == STEPS[-1]:
            want["DragGrid"] = "compiled"
        verify_design(entries, step, batch["rows"])
        check(
            batch["runtime"]["jar_sha256"] == ex.JAR_ID
            and batch["runtime"]["openrocket"] == "23.09"
            and batch["loads"] == [want] * math.ceil(len(batch["rows"]) / 12),
            "Missing class evidence",
        )
        for r in batch["rows"]:
            check(
                r["events"][DEP] <= r["state"]["time_s"] < r["events"]["GROUND_HIT"],
                "Changed or missing input, event or deployment",
            )
    return {step: batch["rows"] for step, batch in batches.items()}


def replay(job):
    record, entry, ref = job
    project = entry["project"]
    descent = partial(
        ex.recovery23.descent,
        gust_step_s=project["wind"]["gust_step_s"],
        max_step_s=project["solver"]["max_step_s"],
    )
    with patch.object(ex.replay, "descent", descent):
        r = ex.replay.matched_descent(
            dict(entry, events=ref["events"]), record, ref["state"]
        )
    return dict(
        id=r["id"],
        start=ref["state"]["time_s"],
        land=r["matched_delta_s"] + ref["events"]["GROUND_HIT"],
    )


def seed_spread(rows):
    result = {}
    for i, name in enumerate(study.COHORT):
        group = rows[i * 8 : i * 8 + 8]

        def span(src, fields, group=group):
            vectors = [[r[src][k] for k in fields] for r in group]
            return max(math.dist(a, b) for a, b in combinations(vectors, 2))

        result[name] = dict(
            apogee_m=span("reference", ["apogee_m"]),
            event_s=span("events", [DEP]),
            callback_s=span("state", ["time_s"]),
            altitude_m=span("state", ["altitude_m"]),
            deployment_xy_m=span("state", ex.replay.FIELDS[:2]),
            deployment_xyz_m=span("state", ex.replay.FIELDS[:3]),
            deployment_velocity_m_s=span("state", ex.replay.FIELDS[3:6]),
            landing_m=span("reference", ["east_m", "north_m"]),
        )
    return result


def describe(values):
    a = np.abs(values)
    check(np.isfinite(a).all(), "Nonfinite measurement")
    return dict(
        n=len(a),
        p95=float(np.percentile(a, 95)),
        maximum=float(np.max(a)),
        median=float(np.median(a)),
    )


def reference_cd(row, body):
    m, deg, height, re, cd, axial, *parts = row
    data = np.array(parts).reshape(5, 4)
    tail = int(body["transition_length_m"] > 0)
    check(
        data[:, 0].tolist() == [1, 1, tail, tail, body["fin_count"]],
        "Unexpected component set",
    )
    friction, pressure, base = (data[:, 0, None] * data[:, 1:]).T
    values = [
        sum(friction[:4]),
        friction[4],
        pressure[0],
        pressure[4],
        pressure[2],
        sum(base),
    ]
    check(abs(sum(values) - cd) < 1e-12, "Component sum mismatch")
    return np.array([*values, cd, axial])


def coefficients(entries, rows, paired):
    diffs, keys = [], []
    for e, r in zip(entries, rows, strict=True):
        if not e["id"].endswith("_geometry"):
            check("grid" not in r, "Unexpected constant CD grid")
            continue
        p = e["project"]
        model = Aerodynamics(p)
        if paired:
            body_ratio(model.base, p)
        loads = ReferenceLoads(model.base.components, model)
        for state, raw in zip(GRID, r["grid"], strict=True):
            check(tuple(raw[:3]) == state, "State grid changed")
            m, deg, _ = state
            loads.mach = m
            cd = model.coefficients(m, raw[3])
            load = partial(geometry_load, loads) if paired else loads.load
            axial = load(math.radians(deg), cd.total, 0.0)[0]
            local = [
                cd.body_friction,
                cd.fin_friction,
                cd.nose_pressure + cd.nose_wave,
                cd.fin_pressure,
                cd.transition_pressure,
                cd.base,
                cd.total,
                axial,
            ]
            diffs.append(local - reference_cd(raw, p["body"]))
            keys.append((r["id"], *state))
    check(len(diffs) == 4320, "Missing states")
    return {
        name: dict(
            **describe(values),
            worst=keys[int(np.argmax(abs(values)))],
            outside=int((abs(values) > 0.001).sum()),
        )
        for name, values in zip(NAMES, np.array(diffs).T, strict=True)
    }


def control_clocks(batches):
    result = {}
    for step in STEPS:
        rows = batches[step]
        result[step] = {}
        for label, flag in (("tumble", True), ("other", False)):
            result[step][label] = describe(
                [
                    r["state"]["time_s"] - r["events"][DEP]
                    for r in rows
                    if ("TUMBLE" in r["events"]) == flag
                ]
            )
    for a, b in zip(STEPS[:-1], STEPS[1:], strict=True):
        pairs = list(zip(batches[a], batches[b], strict=True))
        result[a + "_to_" + b] = dict(
            apogee_m=describe(
                [
                    x["reference"]["apogee_m"] - y["reference"]["apogee_m"]
                    for x, y in pairs
                ]
            ),
            deployment_s=describe(
                [x["events"][DEP] - y["events"][DEP] for x, y in pairs]
            ),
            duration_s=describe([duration(x) - duration(y) for x, y in pairs]),
            landing_m=describe(
                [
                    math.hypot(
                        *(
                            x["reference"][k] - y["reference"][k]
                            for k in ("east_m", "north_m")
                        )
                    )
                    for x, y in pairs
                ]
            ),
        )
    return result


def duration(r):
    return r["events"]["GROUND_HIT"] - r["events"][DEP]


def assess(entries, rows, local, matched, paired):
    coeff = coefficients(entries, rows, paired)
    compiled = old.DATA / "ascent/compiled.json"
    check(normalized(compiled) == COMPILED, "Candidate archive changed")
    candidate = {
        key: (z, d)
        for key, z, d, x, y, path in json.loads(compiled.read_bytes())
        if path == "compiled"
    }
    check(len(candidate) == 120, "Missing isolated results")
    records = []
    for a, b, m in zip(local, rows, matched, strict=True):
        key = a["id"]
        check(
            key == b["id"] == m["id"] and m["start"] == b["state"]["time_s"],
            "Replay drift",
        )
        z, d = a["apogee_m"], a["t_land"] - a["t_dep"]
        if key.endswith("_matched"):
            check(candidate[key] == (z, d), "Changed matched drag")
        if paired:
            z, d = candidate[key]
        records.append(
            dict(
                id=key,
                tumble="TUMBLE" in b["events"],
                apogee_m=z - b["reference"]["apogee_m"],
                full_s=d - duration(b),
                matched_s=m["land"] - b["events"]["GROUND_HIT"],
            )
        )
    stats = {
        k: describe([r[k] for r in records])
        for k in ("apogee_m", "full_s", "matched_s")
    }
    observed = dict(
        coefficient_max=max(c["maximum"] for c in coeff.values()),
        apogee_p95_m=stats["apogee_m"]["p95"],
        matched_p95_s=stats["matched_s"]["p95"],
        full_p95_s=stats["full_s"]["p95"],
    )
    verdict = {k: observed[k] <= limit for k, limit in LIMITS.items()}
    return dict(
        coefficients=coeff,
        stats=stats,
        observed=observed,
        passed=verdict,
        outside=[r["id"] for r in records if abs(r["full_s"]) >= 0.05],
        rows=records,
    )


def review(folder=DATA, recompute=False):
    protocol, baseline, entries, _ = ex.inputs()
    seeds = load(folder, "seeds", protocol, entries)["seeds"]
    batches = load(folder, "refined", protocol, entries)
    rows = batches[STEPS[-1]]
    path = folder / "callback.json"
    if recompute:
        with ProcessPoolExecutor(3) as pool:
            times = list(pool.map(replay, zip(baseline, entries, rows, strict=True)))
        doc = dict(control=digest(rows), times=times)
        with path.open("x") as out:
            json.dump(dict(doc, sha256=digest(doc)), out, allow_nan=False)
    doc = json.loads(path.read_bytes())
    verify_fingerprint(doc)
    check(doc["control"] == digest(rows), "Different replay reference")
    local = ex.load(old.DATA / "external")[0]["local"]
    return dict(
        protocol=study.PROTOCOL,
        limits=LIMITS,
        seeds=seed_spread(seeds),
        clocks=control_clocks(batches),
        **{
            name: assess(entries, rows, local, doc["times"], paired)
            for name, paired in (("product", False), ("isolated", True))
        },
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--folder", type=Path, default=DATA)
    cli.add_argument("--recompute", action="store_true")
    args = cli.parse_args()
    print(json.dumps(review(args.folder, args.recompute), allow_nan=False, indent=2))
