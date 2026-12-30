"""Run unchanged example files in both checkouts. Output relative times, heights and offsets."""

import argparse
from copy import deepcopy
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys

CASES = (
    "三级飞行与脱离级余推",
    "山谷三级与分段回收",
    "山谷两级与六自由度",
    "12级无风平地",
    "12级倒序",
)


def capture(index, method):
    import rocket
    from rocket.flight import simulate
    from rocket.motor import build_motor
    from rocket.project import load_project

    if Path(rocket.__file__).resolve().parents[1] != Path.cwd().resolve():
        raise ValueError("Loaded the wrong checkout")
    name = CASES[index if index < 3 else 0]
    p = load_project(Path("examples") / (name + ".json"))
    if index >= 3:
        p.pop("terrain")
        p["wind"]["speed_m_s"] = 0.0
        p["solver"]["max_time_s"] = 600.0
        p["boosters"] = [
            deepcopy(p["boosters"][(i + index - 3) % 2]) for i in range(12)
        ]
    if method != "original":
        p["solver"].update(method=method, rtol=1.0e-10, atol=1.0e-12)
    digest = hashlib.sha256(
        json.dumps(p, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()
    f = simulate(p, build_motor(p))
    children = [*f["boosters"], *(f[k] for k in ("upper", "payload") if k in f)]
    if not all(part["status"] == "landed" for part in [f, *children]):
        raise ValueError(f"Incomplete flight: {CASES[index]}")
    s = f["summary"]
    b = children[0]["samples"][0]
    return dict(
        input_sha256=digest,
        h0_m=s["launch_cg_height_m"],
        primary_landing_s=s["flight_time_s"],
        landing_xy_m=[f["east_m"], f["north_m"]],
        primary_peak_m=s["primary_apogee_m"],
        first_release_altitude_m=b["altitude_m"],
        first_release_agl_m=b.get("agl_m", b["altitude_m"]),
        child_landing_s=[child["landing_time_s"] for child in children],
    )


def worker(control=False):
    from rocket import __version__

    pairs = {"original": list(range(5)), "LSODA": [0, 2], "DOP853": [0, 2]}
    if control:
        pairs = {"DOP853": pairs["DOP853"]}
    records = {k: {CASES[i]: capture(i, k) for i in ids} for k, ids in pairs.items()}
    print(json.dumps(dict(version=__version__, records=records), allow_nan=False))


def run(checkout, control=False):
    output = subprocess.check_output(
        [
            sys.executable,
            str(Path(__file__).resolve()),
            "--control" if control else "--capture",
        ],
        cwd=checkout,
        env=dict(
            os.environ,
            PYTHONPATH=str(checkout),
            NEBULA_PURE_PYTHON="1" if control else "0",
        ),
    )
    return json.loads(output)


def compare(old, new, control):
    from rocket import __version__

    if old["version"] != "4.0.0" or new["version"] != __version__:
        raise ValueError(f"Expected 4.0.0 and {__version__}")
    summary = {}
    for method, group in old["records"].items():
        cases = summary[method] = {}
        for name, a in group.items():
            b = new["records"][method][name]
            if a["input_sha256"] != b["input_sha256"] or a["h0_m"] != b["h0_m"]:
                raise ValueError(f"Different inputs: {name}")
            # The release check uses the unmodified project settings. Use a
            # same-backend control for the additional tight DOP853 diagnostic.
            same_backend = control[name] if method == "DOP853" else b
            if (
                a["primary_peak_m"] != same_backend["primary_peak_m"]
                or a["child_landing_s"] != same_backend["child_landing_s"]
                or a["input_sha256"] != same_backend["input_sha256"]
            ):
                raise ValueError(
                    f"Changed ascent peak or detached landing times: {method} {name}"
                )
            if (
                abs(
                    a["first_release_altitude_m"]
                    - b["first_release_altitude_m"]
                    - a["h0_m"]
                )
                > 1.0e-10
            ):
                raise ValueError(f"Inconsistent separation datum: {name}")
            cases[name] = dict(
                before=a,
                after=b,
                movement_m=math.dist(a["landing_xy_m"], b["landing_xy_m"]),
                landing_delay_s=b["primary_landing_s"] - a["primary_landing_s"],
                peak_change_m=b["primary_peak_m"] - a["primary_peak_m"],
                max_detached_time_change_s=max(
                    abs(x - y)
                    for x, y in zip(
                        a["child_landing_s"], b["child_landing_s"], strict=True
                    )
                ),
            )
            if method == "DOP853":
                cases[name]["python_control"] = same_backend
    return dict(baseline=old["version"], version=new["version"], results=summary)


if __name__ == "__main__":
    if sys.argv[1:] in (["--capture"], ["--control"]):
        worker(sys.argv[1] == "--control")
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("baseline", type=Path)
        parser.add_argument("candidate", type=Path)
        args = parser.parse_args()
        candidate = args.candidate.resolve()
        control = run(candidate, control=True)["records"]["DOP853"]
        result = compare(run(args.baseline.resolve()), run(candidate), control)
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
