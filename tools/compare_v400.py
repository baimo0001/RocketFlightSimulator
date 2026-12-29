"""Byte comparisons against a separately compiled v4.0.0 checkout on the same machine."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def _capture():
    import rocket
    from rocket.flight import simulate
    from rocket.motor import build_motor
    from rocket.project import load_project
    from rocket.replay import replay_data

    if Path(rocket.__file__).resolve().parents[1] != Path.cwd().resolve():
        raise ValueError("Wrong checkout")
    result = {}
    paths = set()
    for file in sorted(Path("examples").glob("*.json")):
        if file.name == "落点散布设置.json":
            continue
        project = load_project(file)
        if "rigid_body" in project:
            continue
        flight = simulate(project, build_motor(project))
        paths.add(flight["calc_path"])
        digests = []
        for obj in (flight, replay_data(dict(project=project, flight=flight))):
            raw = json.dumps(
                obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            ).encode()
            digests.append(dict(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest()))
        result[file.name] = digests
    if len(result) != 10 or ("compiled" in paths) != (
        os.environ["NEBULA_PURE_PYTHON"] == "0"
    ):
        raise ValueError("Expected ten original projects and the requested backend")
    print(json.dumps(dict(version=rocket.__version__, files=result)))


def compare(root, output):
    results = {}
    for k, b in [("python", "1"), ("compiled", "0")]:
        before, after = [
            json.loads(
                subprocess.check_output(
                    [sys.executable, str(Path(__file__).resolve()), "--capture"],
                    cwd=folder,
                    env=dict(os.environ, PYTHONPATH=str(folder), NEBULA_PURE_PYTHON=b),
                )
            )
            for folder in (root, ROOT)
        ]
        if before["version"] != "4.0.0":
            raise ValueError("Baseline must be 4.0.0")
        if before["files"] != after["files"]:
            raise AssertionError(
                (
                    k,
                    [
                        f
                        for f, v in before["files"].items()
                        if after["files"].get(f) != v
                    ],
                )
            )
        results[k] = before["files"]
    with output.open("x", encoding="utf8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(
        "10 untouched examples × 2 backends × flight and replay: 40 byte comparisons passed"
    )


if __name__ == "__main__":
    if sys.argv[1:] == ["--capture"]:
        _capture()
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("baseline", type=Path)
        parser.add_argument("output", type=Path)
        args = parser.parse_args()
        compare(args.baseline.resolve(), args.output)
