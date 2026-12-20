"""Audit the deployment substitutions and export signed, per-case contributions."""

import argparse
import csv
import gzip
import json
from itertools import permutations
from pathlib import Path

import numpy as np

from tools.research.deployment_substitution import DATA, LIMIT, cases, ex

FACTORS = {1: "H", 2: "V", 4: "T"}
NAMES = ("original", "H", "V", "HV", "T", "HT", "VT", "HVT")


def attribution(row):
    d = {int(k): v * 1000 for k, v in row["errors"].items()}
    effects = {k: [] for k in FACTORS.values()}
    vertical = []
    for order in permutations(FACTORS):
        mask = 0
        for bit in order:
            effects[FACTORS[bit]].append(d[mask] - d[mask | bit])
            if bit == 2 and 8 in d:
                # Split the V block in both possible internal orders.
                vertical.append(
                    (d[mask] - d[mask | 8] + d[mask | 10] - d[mask | 2]) / 2
                )
            mask |= bit
    out = {f"after_{name}_ms": d[k] for k, name in enumerate(NAMES)}
    out["after_apogee_ms"] = d[16]
    for key, values in effects.items():
        out[f"phi_{key}_ms"] = float(np.mean(values))
        out[f"span_{key}_ms"] = max(values) - min(values)
    if vertical:
        out["phi_Vz_ms"] = float(np.mean(vertical))
        out["phi_Vxy_ms"] = out["phi_V_ms"] - out["phi_Vz_ms"]
    out["wait_ms"] = row["wait"] * 1000
    out["clock_ms"] = out["phi_T_ms"] - out["wait_ms"]
    remainder = d[0] - d[7] - sum(out[f"phi_{k}_ms"] for k in FACTORS.values())
    ex.check(abs(remainder) < 1e-9, "Attribution does not close")
    return out


def measure(values):
    a = np.abs(values)
    return dict(
        mean=float(a.mean()),
        median=float(np.median(a)),
        p95=float(np.percentile(a, 95)),
        maximum=float(a.max()),
    )


def summary(rows):
    def col(key):
        return np.array([r[key] for r in rows])

    total = col("after_original_ms")
    result = dict(n=len(rows))
    for k in (*NAMES, "apogee"):
        a = col(f"after_{k}_ms")
        result[k] = dict(
            **measure(a),
            outside=int(sum(abs(a) >= LIMIT * 1000)),
            newly_outside=int(
                sum((abs(a) >= LIMIT * 1000) & (abs(total) < LIMIT * 1000))
            ),
        )
    for key in (
        "phi_H_ms",
        "phi_V_ms",
        "phi_T_ms",
        "phi_Vz_ms",
        "phi_Vxy_ms",
        "wait_ms",
        "clock_ms",
        "after_HVT_ms",
    ):
        x = col(key)
        result[key] = dict(
            **measure(x),
            signed_mean=float(x.mean()),
            fraction=float(x @ np.sign(total) / sum(abs(total))),
        )
    for k in (
        "span_H_ms",
        "span_V_ms",
        "span_T_ms",
        "dz_m",
        "dt_ms",
        "d_apogee_m",
        "dz_minus_d_apogee_m",
    ):
        result[k] = measure(col(k))
    return result


def load_rows(folder):
    def load(name):
        with gzip.open(folder / f"{name}.json.gz") as f:
            return json.load(f)

    raw, tight = load("new"), load("tight")
    lookup = {r["id"]: r for r in tight}
    ex.check(len(raw) == 120 and len(tight) == len(lookup) == 36, "Incomplete archive")
    rows = []
    for r, (group, u, v, m, _, delta) in zip(raw, cases(), strict=True):
        ex.check(
            r["id"] == u["id"]
            and (not r["outside"], r["tumble"]) == group
            and abs(r["errors"]["0"] - delta) < 1e-8
            and abs(r["errors"]["7"] - (m["new"] - v["events"]["GROUND_HIT"])) < 1e-8
            and set(map(int, r["errors"])) == set(range(17)),
            "Wrong baseline or matched replay",
        )
        apogee = u["apogee_m"] - v["reference"]["apogee_m"]
        row = dict(
            id=r["id"],
            tumble=r["tumble"],
            outside=r["outside"],
            dz_m=r["dz"],
            d_apogee_m=apogee,
            dz_minus_d_apogee_m=r["dz"] - apogee,
            dve_m_s=r["dv"][0],
            dvn_m_s=r["dv"][1],
            dvz_m_s=r["dv"][2],
            dt_ms=1000 * r["dt"],
            **attribution(r),
        )
        if r["outside"]:
            t = lookup[r["id"]]
            ex.check(
                abs(
                    t["errors"]["0"]
                    - (
                        u["dop853_tight"][2]
                        - u["t_dep"]
                        - (
                            v["events"]["GROUND_HIT"]
                            - v["events"]["RECOVERY_DEVICE_DEPLOYMENT"]
                        )
                    )
                )
                < 1e-8
                and abs(t["errors"]["7"] - (m["tight"] - v["events"]["GROUND_HIT"]))
                < 1e-8
                and set(map(int, t["errors"])) == {*range(8), 16}
                and t["wait"] == r["wait"],
                "Bad tight replay",
            )
            a = attribution(t)
            row.update(
                {
                    f"dop_{k}": v
                    for k, v in a.items()
                    if k.startswith(("after_", "phi_"))
                }
            )
        rows.append(row)
    return rows


def report(rows):
    groups = dict(
        plain31=[r for r in rows if r["outside"] and not r["tumble"]],
        tumble5=[r for r in rows if r["outside"] and r["tumble"]],
        plain112=[r for r in rows if not r["tumble"]],
        tumble8=[r for r in rows if r["tumble"]],
        all120=rows,
    )
    results = {}
    for name, group in groups.items():
        results[name] = summary(group)
        if name in ("plain31", "tumble5"):
            for k in ("H", "V", "T"):
                key = f"phi_{k}_ms"
                results[name][f"diff_dop_{k}_ms"] = measure(
                    [r[key] - r["dop_" + key] for r in group]
                )
            for k in (*NAMES, "apogee"):
                values = [r[f"dop_after_{k}_ms"] for r in group]
                results[name][f"dop_{k}"] = dict(
                    **measure(values),
                    outside=sum(abs(x) >= LIMIT * 1000 for x in values),
                )
    return results


def export(folder):
    rows = load_rows(folder)
    for name, data in (
        ("cases120", rows),
        ("outside36", [r for r in rows if r["outside"]]),
    ):
        with (folder / f"{name}.csv").open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(data)
    (folder / "summary.json").write_text(
        json.dumps(report(rows), indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path, nargs="?", default=DATA / "substitution")
    export(parser.parse_args().folder)
