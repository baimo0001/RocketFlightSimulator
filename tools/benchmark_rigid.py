"""Alternate two already compiled checkouts on the same host. Time full samples, without GUI or export."""

import argparse
import copy
import gc
import json
import os
from pathlib import Path
import platform
from statistics import median
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
NAMES = ("standard_B", "rigid_flat", "rigid_valley", "two_stage", "powered_three")


def _worker():
    import rocket
    from rocket.project import load_project, validate_project
    from rocket.flight import simulate
    from rocket.motor import build_motor
    from tools.v4_qualification import digest

    if Path(rocket.__file__).resolve().parents[1] != Path.cwd().resolve():
        raise ValueError("Imported a different checkout")
    pair = load_project("examples/山谷两级与六自由度.json")
    pair.pop("variants", None)
    single = copy.deepcopy(pair)
    single.pop("boosters")
    flat = copy.deepcopy(single)
    flat.pop("terrain")
    plain = copy.deepcopy(flat)
    plain.pop("rigid_body")
    triple = load_project("examples/三级飞行与脱离级余推.json")
    projects = dict(zip(NAMES, [plain, flat, single, pair, triple], strict=True))
    for p in projects.values():
        p.pop("variants", None)
        p["solver"]["method"] = "LSODA"
        validate_project(p)
    for line in sys.stdin:
        p = projects[line.strip()]
        gc.collect()
        before = time.perf_counter()
        result = simulate(p, build_motor(p))
        elapsed = time.perf_counter() - before
        parts = [
            result,
            *result.get("boosters", []),
            *[result[k] for k in ("upper", "payload") if k in result],
        ]
        if any(r["status"] != "landed" for r in parts):
            raise ValueError("Incomplete flight")
        row = dict(
            version=rocket.__version__,
            inputs=digest(p),
            seconds=elapsed,
            tracks=len(parts),
            frames=sum(len(x["samples"]) for x in parts),
            solver=result["solver_id"],
            path=result["calc_path"],
            peak_m=result["summary"]["apogee_m"],
            end_s=result["summary"]["flight_time_s"],
        )
        print(json.dumps(row, allow_nan=False), flush=True)
        del parts, result


def _run(process, name):
    process.stdin.write(name + "\n")
    process.stdin.flush()
    line = process.stdout.readline()
    if not line:
        raise RuntimeError("Benchmark worker stopped")
    return json.loads(line)


def compare(old_root, repeats):
    records = {which: {} for which in ("baseline", "candidate")}
    processes = {}
    try:
        for key, root in zip(records, (old_root, ROOT), strict=True):
            env = dict(
                os.environ,
                PYTHONPATH=str(root),
                NEBULA_PURE_PYTHON="0",
                OPENBLAS_NUM_THREADS="1",
                OMP_NUM_THREADS="1",
                VECLIB_MAXIMUM_THREADS="1",
            )
            processes[key] = subprocess.Popen(
                [sys.executable, "-u", str(Path(__file__).resolve()), "--worker"],
                env=env,
                cwd=root,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
            )
        for i in range(repeats + 1):
            for j, name in enumerate(NAMES[::-1] if i % 2 else NAMES):
                for key in list(records)[:: (-1 if (i + j) % 2 else 1)]:
                    data = _run(processes[key], name)
                    seconds = data.pop("seconds")
                    if i == 0:
                        if key == "baseline" and data["version"] != "4.0.0":
                            raise ValueError("Baseline must be 4.0.0")
                        if (name == "standard_B" or key == "candidate") and data[
                            "path"
                        ] != "compiled":
                            raise ValueError("Build both checkouts before comparing")
                        records[key][name] = dict(data, samples_s=[])
                    else:
                        item = records[key][name]
                        if any(item[k] != v for k, v in data.items()):
                            raise ValueError(f"Unstable output {name}")
                        item["samples_s"].append(seconds)
            print("Warmup" if i == 0 else f"Round {i}/{repeats}", flush=True)
    finally:
        for proc in processes.values():
            proc.stdin.close()
            proc.wait()
            proc.stdout.close()
    summary = {}
    for name in NAMES:
        a, b = (records[key][name] for key in records)
        if (
            a["inputs"] != b["inputs"]
            or a["tracks"] != b["tracks"]
            or a["solver"] != b["solver"]
        ):
            raise ValueError("Incompatible inputs")
        old, new = median(a["samples_s"]), median(b["samples_s"])
        summary[name] = dict(
            old_ms=1000 * old,
            new_ms=1000 * new,
            speedup=old / new,
            reduction_pct=100 * (old - new) / old,
        )
    device = platform.processor()
    if sys.platform == "darwin":
        device = subprocess.check_output(
            ["sysctl", "-n", "machdep.cpu.brand_string"], text=True
        ).strip()
    return dict(
        platform=platform.machine(),
        device=device,
        system=platform.platform(),
        python=platform.python_version(),
        warmup=1,
        repeats=repeats,
        measurements=records,
        summary=summary,
        single_passed=summary["rigid_flat"]["speedup"] >= 2.0,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--repeats", type=int, default=9)
    args = parser.parse_args()
    if args.repeats < 3:
        parser.error("At least three repeats")
    report = compare(args.baseline.resolve(), args.repeats)
    with args.output.open("x", encoding="utf8") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
        stream.write("\n")
    print(report["summary"])
    return 0 if report["single_passed"] else 1


if __name__ == "__main__":
    if sys.argv[1:] == ["--worker"]:
        _worker()
    else:
        raise SystemExit(main())
