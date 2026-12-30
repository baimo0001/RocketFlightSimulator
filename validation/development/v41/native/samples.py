"""Compare full non-rigid flight and replay bytes, including terrain and separation.

Generate every input in the candidate checkout once. Each child imports only the
designated checkout, deserializes the same inputs and returns short digests. Run
from the 4.1 repository with both extensions built separately in each checkout.
"""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[4]


def encode(value):
    return json.dumps(
        value, allow_nan=False, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def cases():
    from tools.v2_invariants import fixture
    from tools.v4_qualification import project

    for i in range(800000, 800080):
        yield f"matrix-{i}", fixture(i, "matrix")
    for i in range(50):
        if i % 10 >= 8:  # Early motor detachment requires six degrees of freedom.
            continue
        p = project(i)
        del p["rigid_body"]
        yield f"v4-{i}", p


def capture():
    import rocket
    from rocket.flight import simulate
    from rocket.motor import build_motor
    from rocket.project import validate_project
    from rocket.replay import replay_data

    if Path(rocket.__file__).resolve().parents[1] != Path.cwd().resolve():
        raise ValueError("Wrong checkout")
    records = {}
    for name, p in json.load(sys.stdin.buffer):
        if "rigid_body" in p or name in records:
            raise ValueError(name)
        validate_project(p)
        f = simulate(p, build_motor(p))
        flight = encode(f)
        replay = encode(replay_data(dict(project=p, flight=f)))
        records[name] = dict(
            path=f["calc_path"],
            status=f["status"],
            frames=len(f["samples"]),
            flight=digest(flight),
            replay=digest(replay),
        )
        if len(records) % 20 == 0:
            print(rocket.__version__, len(records), file=sys.stderr, flush=True)
    print(json.dumps(dict(version=rocket.__version__, records=records)))


def run(checkout, pure, inputs):
    output = subprocess.check_output(
        [sys.executable, str(Path(__file__).resolve()), "--capture"],
        cwd=checkout,
        input=inputs,
        env={
            **os.environ,
            "PYTHONPATH": str(checkout),
            "NEBULA_PURE_PYTHON": str(int(pure)),
        },
    )
    return json.loads(output)


def compare(baseline, candidate):
    from rocket import __version__

    projects = list(cases())
    if len({digest(encode(p)) for _, p in projects}) != 120:
        raise ValueError("Expected 120 distinct projects")
    inputs = encode(projects)
    report = dict(inputs_sha256=digest(inputs), cases=len(projects), modes={})
    modes = ("pure_python", "extension_available")
    with ThreadPoolExecutor(max_workers=4) as pool:
        captures = {
            mode: [
                pool.submit(run, d, mode == "pure_python", inputs)
                for d in (baseline, candidate)
            ]
            for mode in modes
        }
    for mode in modes:
        old, new = (task.result() for task in captures[mode])
        if old["version"] != "4.0.0" or new["version"] != __version__:
            raise ValueError(f"Expected 4.0.0 and {__version__}")
        before, after = old["records"], new["records"]
        if list(before) != list(after) or list(before) != [
            name for name, _ in projects
        ]:
            raise ValueError("Incomplete or reordered records")
        paths = Counter(r["path"] for r in after.values())
        if ("compiled" in paths) != (mode == "extension_available"):
            raise ValueError("Unexpected kernel selection")
        report["modes"][mode] = dict(
            paths=paths,
            status=Counter(r["status"] for r in after.values()),
            primary_frames=sum(r["frames"] for r in after.values()),
            baseline_sha256=digest(encode(before)),
            candidate_sha256=digest(encode(after)),
            mismatches={
                k: [a for a, v in r.items() if v != after[k][a]]
                for k, r in before.items()
                if r != after[k]
            },
        )
    return report


if __name__ == "__main__":
    if sys.argv[1:] == ["--capture"]:
        capture()
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("baseline", type=Path)
        parser.add_argument("candidate", type=Path, nargs="?", default=ROOT)
        args = parser.parse_args()
        data = compare(args.baseline.resolve(), args.candidate.resolve())
        print(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False))
        raise SystemExit(any(row["mismatches"] for row in data["modes"].values()))
