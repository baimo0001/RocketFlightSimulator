"""Recompute fixed-grid comparisons from the original runner records without simulating."""

import gzip
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from tools.ci import compatibility
from tools.research import mesh_followup as study
from tools.research import review_platforms as audit
from tools.verify_diagnostics import compare, native_ok, report
from tools.verify_mesh import CONVERGENCE, summary

ROOT = Path("validation/development/mesh_followup")


def compressed(file):
    return json.loads(gzip.decompress((ROOT / (file + ".json.gz")).read_bytes()))


def check_parity():
    source = ROOT / "parity"
    with TemporaryDirectory() as tmp, patch.object(audit, "ROOT", source):
        target = Path(tmp)
        audit.restore(source, target, True)
        if json.loads((source / "paired.json").read_bytes())[
            "retrospective_exceedances"
        ]:
            raise ValueError("Historical 90-case envelope exceeded")
        result = compatibility.collect(target)
        audit.verify(result, source / "compatibility.json")
        if not all(
            g["within_candidate"]
            for pair in result["pairs"].values()
            for g in pair.values()
        ):
            raise ValueError("Expanded compatibility comparison failed")
    linux = compressed("parity/linux-diagnostics")
    local = json.loads(
        gzip.decompress((ROOT.parent / "gust_clock/matrix.json.gz").read_bytes())
    )
    if any(
        a[k] != b[k]
        for a, b in zip(local, linux["rows"], strict=True)
        for k in ("index", "project_hash", "body_hash", "input_hash")
    ):
        raise ValueError("Input drift")
    stats = report(linux["rows"], True)
    if not native_ok(stats) or not audit.matches(
        json.loads(json.dumps(stats)), linux["summary"]
    ):
        raise ValueError("Linux diagnostic regression")
    for name in ("postfix_160", "parity/linux-mesh"):
        data = compressed(name)
        groups = json.loads(json.dumps(summary(data["rows"])))
        if not audit.matches(groups, data["groups"]) or groups["standard"]["over_1mm"]:
            raise ValueError(("Mesh summary drift", name))
        print(
            name,
            groups["compat"]["over_1mm"],
            groups["compat"]["landing_mm"]["maximum"],
        )


def check_controls():
    controls = compressed("friction")
    meshes = compressed("postfix_160")["convergence"]
    if [r["index"] for r in controls] != list(CONVERGENCE):
        raise ValueError("Changed convergence cohort")
    for r, recorded in zip(controls, meshes, strict=True):
        if not audit.matches(r["raw"], recorded):
            raise ValueError("Convergence drift")
        for key in ("raw", "before", "crossing", "peak_only", "both"):
            if key not in r:
                if r["index"] == 100 or key in ("raw", "before", "crossing"):
                    raise ValueError("Missing control")
                continue
            m = r[key] if key == "raw" else r[key]["result"]
            for metric, order in m["observed_order"].items():
                a, b = m["h_vs_half"][metric], m["half_vs_quarter"][metric]
                expected = math.log2(a / b) if min(a, b) > 1e-12 else None
                if not audit.matches(order, expected):
                    raise ValueError("Changed order")


def check_grid(name):
    boundary = name == "boundary"
    folder = ROOT / name
    local = compressed(name + "_local")["rows"]
    if boundary:
        audit.verify(
            {m: compare(local, m) for m in ("original", "candidate")},
            ROOT / "diagnostics.json",
        )
    groups = study.analyze(local, boundary)["candidate"]
    if groups["additional_60"]["failures"] != ([] if boundary else [180, 202]):
        raise ValueError("Local outcome changed")
    with TemporaryDirectory() as tmp:
        for platform in study.PLATFORMS:
            with ZipFile(folder / ("grid-" + platform + ".zip")) as z:
                payload = z.read(platform + ".json")
                (Path(tmp) / (platform + ".json")).write_bytes(payload)
        result = study.collect(Path(tmp), boundary)
        with ZipFile(folder / "grid-report.zip") as z:
            saved = json.loads(z.read("report.json"))
        # The initial job predates the subdivision counter.
        if not boundary:
            for g in [
                *result["pairs"].values(),
                *(
                    g
                    for platform in result["platforms"].values()
                    for g in platform.values()
                ),
            ]:
                for entry in g.values():
                    if entry.pop("boundary_flights") != 0:
                        raise ValueError("Unexpected segmentation")
        if not audit.matches(result, saved):
            raise ValueError(("Archived native report differs", name))
    expected = (
        [] if boundary else [[p, "additional_60", [180, 202]] for p in study.PLATFORMS]
    )
    if result["failures"] != expected:
        raise ValueError(("Different outcome", result["failures"]))
    print(name, "recorded failures", result["failures"])


if __name__ == "__main__":
    check_parity()
    check_controls()
    check_grid("uniform")
    check_grid("boundary")
