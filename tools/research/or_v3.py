"""Collect the registered 23.09 controls in an isolated JVM. Never patch the product."""

import argparse
import csv
import gzip
import hashlib
import math
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tools import v2_grid
from tools.research import or_controls as old
from tools.research.gust_external import check, sha
from tools.rules_dataset import canonical, digest

ex = old.ex
DATA = old.DATA.parent / "v3"
PROTOCOL = "552f1d7c199f7ce03add5a854c7bab99a1b246702b4d8952478ba8d3d237b948"
SEEDS = range(12345, 12353)
COHORT = (
    "35_matched",
    "24_geometry",
    "30_geometry",
    "01_matched",
    "06_geometry",
    "11_geometry",
    "40_matched",
    "53_matched",
)
STEPS = ("0.005", "0.002", "0.001")
SOURCES = {
    "AbstractEulerStepper": old.SOURCE,
    "RK4SimulationStepper": "5c24d7d25b056e028b9cf70a5609d82754298f9ae0a3e9f5ddbb5e17860f9614",
}
DEP = "RECOVERY_DEVICE_DEPLOYMENT"


def modified(text, before, after):
    check(text.count(before) == 1, "Changed source anchor: " + before)
    return text.replace(before, after)


def build(root, jar, protocol, source):
    info = old.compile_classes(root, jar, protocol)
    if source is None:
        return info
    helper = root / "OpenRocketReference.java"
    text = modified(
        helper.read_text(),
        "options.setTimeStep(.002);",
        'options.setTimeStep(n("ascent_step_s"));',
    )
    point = "if(nativeFixture)sim.simulate();else sim.simulate(listener);"
    text = modified(
        text,
        point,
        point
        + """
        if (options.getTimeStep() != n("ascent_step_s"))
            throw new IllegalStateException("Unexpected ascent step");
        if (!matched && n("ascent_step_s") == .001)
            DragGrid.write(rocket.getSelectedConfiguration(), output);
    """,
    )
    helper.write_bytes(text.encode())
    grid = Path(__file__).with_name("DragGrid.java")
    files = [helper, grid]
    for name, fingerprint in SOURCES.items():
        src = source / (name + ".java")
        check(sha(src) == fingerprint, "Unexpected upstream " + name)
        text = src.read_text()
        if name == "RK4SimulationStepper":
            text = modified(
                text, "PITCH_YAW_RANDOM = 0.0005;", "PITCH_YAW_RANDOM = 0.0;"
            )
        else:
            text = modified(
                text,
                "double timeStep = RECOVERY_TIME_STEP;",
                "double timeStep = this instanceof BasicLandingStepper ? 0.001 : RECOVERY_TIME_STEP;",
            )
            anchor = "timeStep = Math.max(timeStep, MIN_TIME_STEP);"
            text = modified(
                text,
                anchor,
                anchor
                + """
        if (this instanceof BasicTumbleStepper && status.getEventQueue().peek() != null) {
            double remaining = status.getEventQueue().peek().getTime() - status.getSimulationTime();
            if (remaining > 0) timeStep = Math.min(timeStep, remaining);
        }""",
            )
        target = root / src.name
        target.write_bytes(text.encode())
        files.append(target)
    subprocess.run(
        [
            "javac",
            "--release",
            "17",
            "-encoding",
            "UTF-8",
            "-cp",
            jar,
            "-d",
            root,
            *files,
        ],
        check=True,
    )
    info.update(
        sources=SOURCES,
        compiled_inputs={f.name: sha(f) for f in files},
        classes={f.name: sha(f) for f in root.rglob("*.class")},
    )
    return info


def design(entries, mode):
    by_id = {r["id"]: r for r in entries}
    jobs = []
    if mode == "seeds":
        for suffix in COHORT:
            for seed in SEEDS:
                key = "prospective_" + suffix
                jobs.append((by_id[key], f"{key}_{seed}", f"simulation_seed={seed}"))
    else:
        check(mode in STEPS, "Unknown step")
        jobs = [(r, r["id"], "ascent_step_s=" + mode) for r in entries]
    expected, props = [], {}
    for entry, alias, arg in jobs:
        base = ex.properties(entry)
        suffix = "rail_trace_end_s=0.001\n"

        def fingerprint(s):
            return hashlib.sha256(s.encode()).hexdigest()

        check(
            fingerprint(base + suffix) == entry["runtime"]["properties_sha256"],
            "Changed frozen input",
        )
        props[alias] = base + arg + "\n"
        runtime = dict(
            entry["runtime"], properties_sha256=fingerprint(props[alias] + suffix)
        )
        expected.append(dict(entry, id=alias, runtime=runtime))
    return expected, props


def origins(folder, jar, classes, count, mode):
    want = {
        "net.sf.openrocket.simulation." + n: jar if mode == "seeds" else classes
        for n in SOURCES
    }
    want["OpenRocketReference"] = classes
    want["net.sf.openrocket.aerodynamics.BarrowmanCalculator"] = jar
    if mode == STEPS[-1]:
        want["DragGrid"] = classes
    loads = []
    for log in sorted(folder.glob("load-*.log")):
        seen = {}
        for line in log.read_text().splitlines():
            head, _, location = line.partition(" source: ")
            key = head.split()[-1]
            if key not in want:
                continue
            uri = want[key].as_uri().replace("file:///", "file:/")
            check(
                location.rstrip("/") == uri, f"Class origin mismatch {key} {location}"
            )
            seen[key] = "jar" if want[key] == jar else "compiled"
        # java -version creates an otherwise empty log for this purpose.
        if seen:
            check(set(seen) == set(want), "Incomplete JVM class load evidence")
            loads.append(seen)
    check(len(loads) == math.ceil(count / 12), "Missing class origins")
    return loads


def capture(folder, jar, classes, entries, mode, workers):
    folder.mkdir()
    expected, props = design(entries, mode)
    log = f"-Xlog:class+load=info:file={folder}/load-%p.log"
    with (
        patch.dict(os.environ, JAVA_TOOL_OPTIONS=log),
        patch.object(v2_grid, "properties", lambda r: props[r["id"]]),
    ):
        ex.runtime.cache_clear()
        actual = ex.reference(
            ex.design(expected), folder, jar, classes, workers=workers
        )
    batch = ex.pack_external(expected, actual, folder)
    host = batch["runtime"]
    host["jdk"] = host["jdk"].removeprefix(
        "Picked up JAVA_TOOL_OPTIONS: " + log + " | "
    )
    host["javac"] = host["javac"].splitlines()[-1]
    batch["loads"] = origins(folder, jar, classes, len(actual), mode)
    for r in batch["rows"]:
        path = folder / r["id"]
        with (path / "deployment-states.csv").open() as stream:
            check(len(list(csv.DictReader(stream))) == 1, "Expected one deployment")
        if mode == STEPS[-1] and r["id"].endswith("_geometry"):
            with (path / "drag.csv").open() as stream:
                r["grid"] = [list(map(float, row)) for row in csv.reader(stream)]
    return batch


def collect(mode, output, jar, source=None, workers=3):
    check(
        sha(jar) == ex.JAR_ID and not output.exists(),
        "Expected frozen JAR and new file",
    )
    check(sha(ex.ROOT / "docs/V3_PROTOCOL.md") == PROTOCOL, "Changed protocol")
    check((mode == "seeds") == (source is None), "Seeds must use the unmodified JAR")
    protocol, _, entries, _ = ex.inputs()
    result = dict(protocol=PROTOCOL, code=sha(Path(__file__)), batches={})
    with TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        classes = root / "classes"
        result["build"] = build(classes, jar, protocol, source)
        for name in ["seeds"] if mode == "seeds" else STEPS:
            print("Capturing", name, flush=True)
            result["batches"][name] = capture(
                root / name, jar, classes, entries, name, workers
            )
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("xb") as stream:
        stream.write(
            gzip.compress(canonical(dict(result, sha256=digest(result))), mtime=0)
        )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("seeds", "refined"))
    p.add_argument("output", type=Path)
    p.add_argument("--jar", type=Path, required=True)
    p.add_argument("--source", type=Path)
    p.add_argument("--workers", type=int, default=3)
    a = p.parse_args()
    collect(a.mode, a.output, a.jar.resolve(), a.source, a.workers)


if __name__ == "__main__":
    main()
