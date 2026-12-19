"""Verify archived native runs, keeping failed compatibility gates visible."""

import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from tools.ci import compatibility, fixed_platform, paired_platforms
from tools.v2_parity import read
from tools.v2_revised_checks import common, revised

ROOT = Path("validation/development/review")
DATA = ROOT / "platforms"
PLATFORMS = paired_platforms.PLATFORMS


def matches(a, b):
    """Roundoff allowance for recomputed statistics, exact keys, indices and decisions."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(matches(x, b[k]) for k, x in a.items())
    if isinstance(a, list):
        return len(a) == len(b) and all(matches(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, float):
        return math.isfinite(a) and math.isclose(a, b, abs_tol=1e-14, rel_tol=1e-12)
    return a == b


def verify(value, path):
    if not matches(json.loads(json.dumps(value, allow_nan=False)), json.loads(path.read_bytes())):
        raise ValueError(("Archived result differs", path))


def restore(src, out, expanded):
    baseline = json.loads(fixed_platform.BASELINE.read_bytes())["rows"]
    for name in PLATFORMS:
        folder = out / ("parity-" + name)
        folder.mkdir(parents=True)
        with ZipFile(src / (folder.name + ".zip")) as z:
            for a, b in (("standard", "standard_repeat"), ("invariants", "repeat")):
                if z.read(a + ".csv") != z.read(b + ".csv"):
                    raise ValueError(("Nonidentical same-build repeat", name, a))
                for key in (a, b):
                    (folder / (key + ".csv")).write_bytes(z.read(key + ".csv"))
            fixed = json.loads(z.read("fixed.json"))
            diff = fixed_platform.compare(baseline, fixed["rows"])
            if diff["violations"] or not matches(diff, fixed["comparison"]):
                raise ValueError(("Fixed comparison failed", name))
            if expanded:
                (folder / "fixed.json").write_bytes(z.read("fixed.json"))
                (folder / "compat600.json").write_bytes(z.read("compat600.json"))
                old = read(folder / "invariants.csv")
                for r in json.loads(z.read("compat600.json"))["rows"][:90]:
                    previous = old[r["index"]]
                    if (
                        previous["project_hash"] != r["project_hash"]
                        or previous["order"].split("/") != r["order"]
                        or previous["status"] != r["status"]
                        or float(previous["time_s"]) != r["time_s"]
                        or float(previous["apogee_m"]) != r["apogee_m"]
                        or [float(previous[k]) for k in ("east_m", "north_m")] != r["xy"]
                    ):
                        raise ValueError(("Inconsistent overlap", name, r["index"]))
    paired = paired_platforms.report(out)
    paired["retrospective_exceedances"] = paired_platforms.check(
        paired, json.loads(paired_platforms.BASELINE.read_bytes())
    )
    verify(paired, ROOT / "paired.json" if expanded else DATA / "first-paired.json")
    print("Recorded exceedances", src, paired["retrospective_exceedances"])


def check():
    with TemporaryDirectory() as target:
        old, current = Path(target) / "first", Path(target) / "latest"
        restore(DATA / "initial", old, False)
        restore(DATA, current, True)
        expanded = compatibility.collect(current)
        verify(expanded, ROOT / "compatibility.json")
        for pair, outcome in expanded["pairs"].items():
            print(pair, "candidate within bounds", outcome["all_600"]["within_candidate"])
        for name in PLATFORMS:
            for table in ("standard", "invariants"):
                tables = [
                    common(read(folder / ("parity-" + name) / (table + ".csv")))
                    for folder in (old, current)
                ]
                print(name, table, "between runs", revised(*tables)["maximum"])


if __name__ == "__main__":
    check()
