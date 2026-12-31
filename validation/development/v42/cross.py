"""Eight pre-registered C1 cases and the historical OpenRocket comparison."""

import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
import subprocess

import numpy as np

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "v41/external"
sys.path.insert(0, str(OLD))
import common  # noqa: E402

RULES = HERE.parents[1] / "release/v42/gates.json"
C1 = json.loads(RULES.read_bytes())["C1"]
ORIGINAL = deepcopy(common.P)


def setup(row):
    p = deepcopy(ORIGINAL)
    values = dict(zip(C1["columns"], row, strict=True))
    p["parts"][-1]["position_m"] = values.pop("payload_position_m")
    p.update(values)
    common.P.update(p)


def rocketpy(work):
    import rocketpy41

    for i, case in enumerate(C1["cases"]):
        setup(case)
        folder = work / str(i) / "rp/single-matched"
        folder.mkdir(parents=True)
        rocketpy41.run("matched", folder)


def compare(work, jar, python):
    import measure as m

    m.check_freeze()
    work.mkdir(parents=True)
    if common.P["rocketpy_version"] != C1["version"]:
        raise ValueError("Unexpected engine")
    subprocess.run([python, __file__, work, "--external"], check=True)
    report = dict(
        gates_sha256=sha256(RULES.read_bytes()).hexdigest(), cases=[], openrocket={}
    )
    # Retain the v4.1 measurement path, also collect the pre-registered speed cut.
    original = m.angle_audit

    def audit(t, angles, selected, deploy, states):
        data = original(t, angles, selected, deploy, states)
        air = np.linalg.norm(
            np.asarray(states)[:, :3] - np.array([*common.wind(), 0]), axis=1
        )
        fast = selected & (air >= C1["air_min_m_s"])
        data.update(
            fast_n=int(fast.sum()),
            fast_deg=float(max(angles[fast])) if fast.any() else None,
        )
        return data

    m.angle_audit = audit
    for i, case in enumerate(C1["cases"]):
        setup(case)
        folder = work / str(i)
        records, traces = {}, {}
        for key, rows in [
            ("RFS", m.rfs("single", "matched")),
            ("RP", m.rocketpy(folder, "single", "matched")),
        ]:
            name = key + "/single/matched/main"
            (pair,) = rows
            records[name], traces[name] = pair
        m.check_inputs(records)
        dif = m.differences(records, traces)["RP/single/matched/main"]
        fast = [r["audit"]["angle_check"]["fast_deg"] for r in records.values()]
        dif["full_max_alpha_deg"] = dif["max_alpha_deg"]
        dif["max_alpha_deg"] = None if None in fast else fast[0] - fast[1]
        failures = [
            k
            for k, limit in C1["limits"].items()
            if dif[k] is None or not abs(dif[k]) <= limit
        ]
        margin = (common.polar(False)[1] - common.initial(False)[1]) / common.P[
            "diameter_m"
        ]
        report["cases"].append(
            dict(
                index=i,
                inputs=case,
                margin_cal=margin,
                records=records,
                differences=dif,
                failures=failures,
            )
        )
        m.save_traces(folder / "roll.csv", traces)
        print(i, failures, flush=True)
    report["passed"] = not any(r["failures"] for r in report["cases"])
    common.P.update(deepcopy(ORIGINAL))
    # Same Java harness as 4.1, only matched cases. RP was already run above.
    if sha256(jar.read_bytes()).hexdigest() != common.P["jar_sha256"]:
        raise ValueError("Unexpected JAR")
    common.write_properties(work / "inputs.properties")
    (work / "logger.xml").write_text(
        '<configuration><root level="OFF"/></configuration>\n'
    )
    subprocess.run(
        [
            "javac",
            "-encoding",
            "UTF-8",
            "-cp",
            jar,
            "-d",
            work,
            OLD / "OpenRocket41.java",
        ],
        check=True,
    )
    import os

    subprocess.run(
        [
            "java",
            "-Djava.awt.headless=true",
            "-Duser.home=" + str(work / "or-home"),
            "-Dlogback.configurationFile=" + str(work / "logger.xml"),
            "-Duser.language=en",
            "-cp",
            os.pathsep.join([str(work), str(jar)]),
            "OpenRocket41",
            work / "inputs.properties",
            work / "or",
            "single/matched",
            "serial/matched",
        ],
        check=True,
    )
    records, traces = {}, {}
    for name in ("single", "serial"):
        for key, rows in [
            ("RFS", m.rfs(name, "matched")),
            ("OR", m.openrocket(work, name, "matched")),
        ]:
            for n, (rec, trace) in enumerate(rows):
                k = "/".join([key, name, "matched", "booster" if n else "main"])
                records[k], traces[k] = rec, trace
    m.check_inputs(records)
    report["openrocket"] = dict(
        records=records, differences=m.differences(records, traces)
    )
    m.save_traces(work / "roll-or.csv", traces)
    m.json_dump(work / "cross.json", report)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("work", type=Path)
    cli.add_argument("--jar", type=Path)
    cli.add_argument("--rocketpy", type=Path)
    cli.add_argument("--external", action="store_true")
    a = cli.parse_args()
    if a.external:
        rocketpy(a.work)
    else:
        compare(a.work.resolve(), a.jar, a.rocketpy)
