"""After scoring, test the effect of changing one model definition at a time."""

import argparse
import math
import os
from pathlib import Path
import subprocess

import numpy as np

from common import HERE, P, write_properties
from measure import json_dump, openrocket, read_csv, rfs_run, fingerprint
from score import digest, read, score

PRIMARY = (
    "control",
    "gyro",
    "normal",
    "damp",
    "gyro_normal",
    "gyro_damp",
    "gyro_normal_damp",
)
PROBES = {
    "single": PRIMARY,
    "serial": (
        *PRIMARY,
        "split",
        "axial",
        "section",
        "flow",
        "gyro_normal_damp_split",
        "gyro_normal_damp_split_section",
        "gyro_normal_damp_split_section_axial",
        "gyro_normal_damp_split_section_axial_flow",
    ),
}


def simulate(jar, work):
    if digest(jar) != P["jar_sha256"]:
        raise ValueError("Unexpected OpenRocket binary")
    write_properties(work / "inputs.properties")
    (work / "logger.xml").write_text(
        '<configuration><root level="OFF"/></configuration>\n'
    )
    subprocess.run(
        [
            "javac",
            "-encoding",
            "UTF-8",
            "-cp",
            str(jar),
            "-d",
            str(work),
            str(HERE / "OpenRocket41.java"),
            str(HERE / "Attribution41.java"),
        ],
        check=True,
    )
    subprocess.run(
        [
            "java",
            "-Djava.awt.headless=true",
            "-Duser.language=en",
            "-Duser.home=" + str(work / "or-home"),
            "-Dlogback.configurationFile=" + str(work / "logger.xml"),
            "-cp",
            os.pathsep.join((str(work), str(jar))),
            "Attribution41",
            str(work / "inputs.properties"),
            str(work / "or"),
            *(f"{name}/{v}" for name, variants in PROBES.items() for v in variants),
        ],
        check=True,
    )


def positions(t, east, north, metrics):
    rows = {}
    for label in ("peak", "deployment", "landing"):
        moment = metrics[label + "_s"]
        if not t[0] <= moment <= t[-1]:
            raise ValueError("Position outside trajectory")
        rows[label] = np.array([np.interp(moment, t, col) for col in (east, north)])
    if not np.allclose(
        rows["landing"], [metrics["east_m"], metrics["north_m"]], atol=1e-8, rtol=0
    ):
        raise ValueError("Frozen and current positions disagree")
    return rows


def reference_positions(records, name):
    # Recompute RFS to recover EN coordinates at apogee and at deployment.
    raw, _ = rfs_run(name, "matched")
    result = {}
    for index, item in enumerate([raw, *raw.get("boosters", ())]):
        branch = "booster" if index else "main"
        stats = item.get("summary", item)
        metrics = records[f"RFS/{name}/matched/{branch}"]["metrics"]
        if (
            stats["apogee_time_s"] != metrics["peak_s"]
            or stats["apogee_m"] != metrics["peak_m"]
        ):
            raise ValueError("RFS peak changed since the scored run")
        table = np.array(
            [[r[k] for k in ("time_s", "east_m", "north_m")] for r in item["samples"]]
        )
        result[branch] = positions(*table.T, metrics)
    return result


def decompose(ref, candidate):
    """Subtract signed vectors at each engine's own events, then take lengths."""
    diff = {k: ref[k] - candidate[k] for k in ref}
    diff["peak_to_deployment"] = diff["deployment"] - diff["peak"]
    diff["deployment_to_landing"] = diff["landing"] - diff["deployment"]
    return {
        k: {"en_m": v.tolist(), "distance_m": math.hypot(*v)} for k, v in diff.items()
    }


def analyse(work):
    frozen = HERE / "second"
    if score(frozen) != read(frozen / "score.json"):
        raise ValueError("Primary scores changed")
    records = read(frozen / "observations.json")["records"]
    comparisons = {}
    for name, variants in PROBES.items():
        reference = reference_positions(records, name)
        for variant in variants:
            rows = openrocket(work, name, variant)
            for i, (result, _) in enumerate(rows):
                branch = "booster" if i else "main"
                primary = records[f"OR/{name}/matched/{branch}"]["metrics"]
                ref = records[f"RFS/{name}/matched/{branch}"]["metrics"]
                actual = result["metrics"]
                if variant == "control" and primary != actual:
                    raise ValueError(
                        "The listener control did not reproduce the original OR run"
                    )
                data = read_csv(work / "or" / f"{name}-{variant}" / f"{i}.csv")
                candidate = positions(data["time"], data["east"], data["north"], actual)
                comparisons[f"{name}/{variant}/{branch}"] = {
                    "max_alpha_deg": actual["max_alpha_deg"],
                    "delta_max_alpha_deg": ref["max_alpha_deg"]
                    - actual["max_alpha_deg"],
                    "delta_peak_m": ref["peak_m"] - actual["peak_m"],
                    "delta_peak_s": ref["peak_s"] - actual["peak_s"],
                    "delta_landing_s": ref["landing_s"] - actual["landing_s"],
                    "separation_z_m": result["audit"].get("separation_z_m"),
                    "horizontal": decompose(reference[branch], candidate),
                }
    return comparisons


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--jar", type=Path, required=True)
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(parents=True)
    simulate(args.jar.resolve(), work)
    data = {
        "interpretation": "Post-score equation sensitivities, excluded from every pass count",
        "runs": sum(map(len, PROBES.values())),
        "rfs_solver_sha256": fingerprint(),
        "sha256": {
            name: digest(HERE / name)
            for name in (
                "attribute.py",
                "Attribution41.java",
                "frozen.json",
                "second/score.json",
            )
        },
        "records": analyse(work),
    }
    json_dump(work / "attribution.json", data)
    print(data["runs"], "diagnostic flights,", len(data["records"]), "tracks")


if __name__ == "__main__":
    main()
