"""Align rail crossing, burnout, physical apex and the separate recovery trigger."""

import csv
import gzip
import json
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from scipy.optimize import brentq

from tools.research import ascent_local, ascent_restart
from tools.research.deployment_substitution import DATA, cases, ex

ROOT = DATA / "ascent"
KEYS = ("rail", "burn", "apex", "trigger")


def sample(a, b, t):
    dt = b[0] - a[0]
    ex.check(0 < dt <= 0.00401 and a[0] <= t <= b[0], "Bad event bracket")
    u = (t - a[0]) / dt
    result = a + u * (b - a)
    # Cubic Hermite position with measured endpoint velocities. Interpolate
    # velocities directly to avoid differentiating data across thrust changes.
    result[1:4] = (1 - u) ** 2 * ((1 + 2 * u) * a[1:4] + u * dt * a[4:7]) + u * u * (
        (3 - 2 * u) * b[1:4] - (1 - u) * dt * b[4:7]
    )
    return result


def aligned(r):
    a = np.asarray(r["samples"])
    event = r["events"]
    length = r["reference"]["effective_rail_m"]
    ex.check(np.all(np.diff(a[:, 0]) > 0), "State order")

    def at(t):
        j = int(np.searchsorted(a[:, 0], t))
        if j < len(a) and a[j, 0] == t:
            return a[j]
        return sample(a[j - 1], a[j], t)

    def cross(values, func):
        (i,) = np.flatnonzero((values[:-1] < 0) & (values[1:] >= 0))
        t = brentq(
            lambda t: func(sample(a[i], a[i + 1], t)), a[i, 0], a[i + 1, 0], xtol=1e-14
        )
        return at(t)

    # All positions up to rail exit are collinear with the guide.
    rail = cross(
        np.linalg.norm(a[:, 1:4], axis=1) - length,
        lambda s: np.linalg.norm(s[1:4]) - length,
    )
    apex = cross(-a[:, 6], lambda s: -s[6])
    burn = at(event["BURNOUT"])
    native = dict(
        rail=rail,
        burn=burn,
        apex=apex,
        trigger=at(event["APOGEE"]),
        rod_event=at(event["LAUNCHROD"]),
    )
    ex.check(
        rail[0] <= native["rod_event"][0] + 1e-8
        and rail[0] < burn[0] < apex[0] < native["trigger"][0],
        "Event order",
    )
    return {k: v[[0, 3, 4, 5, 6]].tolist() for k, v in native.items()}, burn[1:]


def run_one(job):
    r, p = job
    key = r["id"]
    entry = dict(id=key, project=p)
    ref, y = aligned(r)
    local = ascent_local.collect(entry)
    replay = ascent_restart.replay(entry, y)
    ex.check(abs(replay["base"] - local["apex"][1]) < 1e-8, key)
    return dict(id=key, local=local, reference=ref, peaks=replay)


def load(folder):
    with gzip.open(folder / "ascent.json.gz") as f:
        raw = json.load(f)
    cohort = {u["id"]: (u, v, p) for g, u, v, _, p, _ in cases() if not any(g)}
    ex.check(
        len(raw["rows"]) == len(cohort) == 31
        and {r["id"] for r in raw["rows"]} == set(cohort),
        "Cohort",
    )
    for r in raw["rows"]:
        u, v, p = cohort[r["id"]]
        ex.check(
            r["properties_sha256"] == v["properties_sha256"]
            and "TUMBLE" not in r["events"],
            "Different input",
        )
        for k in ("LAUNCHROD", "BURNOUT", "APOGEE", "RECOVERY_DEVICE_DEPLOYMENT"):
            ex.check(abs(r["events"][k] - v["events"][k]) < 1e-8, r["id"] + " " + k)
        ex.check(
            abs(r["reference"]["apogee_m"] - v["reference"]["apogee_m"]) < 1e-7,
            r["id"] + " apex",
        )
    return raw, cohort


def run(folder):
    raw, cohort = load(folder)
    with ProcessPoolExecutor(4) as pool:
        rows = list(pool.map(run_one, [(r, cohort[r["id"]][2]) for r in raw["rows"]]))
    (folder / "replay.json").write_text(
        json.dumps(rows, indent=2, allow_nan=False) + "\n"
    )


def describe(x):
    v = np.asarray(x)
    return dict(
        mean=float(v.mean()),
        abs_mean=float(abs(v).mean()),
        abs_median=float(np.median(abs(v))),
        abs_p95=float(np.percentile(abs(v), 95)),
        abs_max=float(abs(v).max()),
    )


def summarize(rows):
    def col(k):
        return np.array([r[k] for r in rows])

    total = col("apex_dz_m")
    s = dict(count=len(rows))
    for key in rows[0]:
        if key == "id" or key.startswith(("local_", "or_")):
            continue
        v = col(key)
        s[key] = describe(v)
        if key in ("guide_m", "powered_m", "coast_m", "inherited_m", "remaining_m"):
            s[key]["fraction"] = float(v @ np.sign(total) / sum(abs(total)))
    return s


def analyze(folder=ROOT):
    raw, cohort = load(folder)
    simulations = json.loads((folder / "replay.json").read_text())
    records = []
    for r, sim in zip(raw["rows"], simulations, strict=True):
        k = r["id"]
        ref, _ = aligned(r)
        u, v, p = cohort[k]
        local = sim["local"]
        ex.check(
            sim["id"] == k
            and ex.matches(sim["reference"], ref)
            and abs(local["apex"][1] - u["apogee_m"]) < 1e-8,
            "Stale replay",
        )
        row = dict(id=k)
        for event in KEYS:
            a, b = np.array(local[event]), np.array(ref[event])
            for src, y in (("local", a), ("or", b)):
                for name, x in zip(
                    ("t_s", "z_m", "ve_m_s", "vn_m_s", "vz_m_s", "speed_m_s"),
                    [*y, np.linalg.norm(y[2:])],
                    strict=True,
                ):
                    row[f"{src}_{event}_{name}"] = float(x)
            for name, x in zip(
                (
                    "dt_ms",
                    "dz_m",
                    "dve_m_s",
                    "dvn_m_s",
                    "dvz_m_s",
                    "dspeed_m_s",
                    "velocity_distance_m_s",
                ),
                [
                    1000 * (a[0] - b[0]),
                    *(a - b)[1:],
                    np.linalg.norm(a[2:]) - np.linalg.norm(b[2:]),
                    np.linalg.norm(a[2:] - b[2:]),
                ],
                strict=True,
            ):
                row[f"{event}_{name}"] = float(x)
        peaks = sim["peaks"]
        ex.check(
            abs(peaks["base"] - u["apogee_m"]) < 1e-8 and abs(row["burn_dt_ms"]) < 1e-6,
            "Boundary mismatch",
        )
        row.update(
            guide_m=row["rail_dz_m"],
            powered_m=row["burn_dz_m"] - row["rail_dz_m"],
            coast_m=row["apex_dz_m"] - row["burn_dz_m"],
            inherited_m=peaks["base"] - peaks["all"],
            remaining_m=peaks["all"] - ref["apex"][1],
            after_H_m=peaks["H"] - ref["apex"][1],
            after_V_m=peaks["V"] - ref["apex"][1],
            rail_event_lag_ms=1000 * (ref["rod_event"][0] - ref["rail"][0]),
            apex_event_lag_ms=1000 * (ref["trigger"][0] - ref["apex"][0]),
            peak_sampling_m=ref["apex"][1] - v["reference"]["apogee_m"],
            deployment_dz_m=u["entry"][3] - v["state"]["altitude_m"],
        )
        records.append(row)
    groups = {
        "all": records,
        "geometry": [r for r in records if r["id"].endswith("geometry")],
        "matched": [r for r in records if r["id"].endswith("matched")],
    }
    return records, {name: summarize(group) for name, group in groups.items()}


def export(folder=ROOT):
    records, stats = analyze(folder)
    with (folder / "stages.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(records[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)
    (folder / "summary.json").write_text(
        json.dumps(stats, indent=2, allow_nan=False) + "\n"
    )


if __name__ == "__main__":
    run(ROOT)
    export()
