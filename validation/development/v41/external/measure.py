"""Collect fresh native six-DOF runs. Raw engine traces stay in a private scratch directory."""

import argparse
import csv
import hashlib
from datetime import datetime, timezone
from importlib.metadata import version
import json
import math
import os
from pathlib import Path
import platform
import subprocess
import sys

import numpy as np

from score import check_freeze, digest
from common import HERE, P, OR_VARIANTS, RFS_VARIANTS, RP_VARIANTS, initial, polar, wind, write_properties

ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT))
os.environ["NEBULA_PURE_PYTHON"] = "1"

from rfs41 import run as rfs_run, alpha  # noqa: E402 (force the product reference path first)
from tools.v4_qualification import fingerprint  # noqa: E402


def json_dump(path, value):
    path.write_text(
        json.dumps(value, sort_keys=True, indent=2, allow_nan=False, ensure_ascii=False) + "\n",
        encoding="utf8",
    )


def engine_runs(jar, rocketpy, work):
    with jar.open("rb") as stream:
        binary = hashlib.file_digest(stream, "sha256").hexdigest()
    if binary != P["jar_sha256"]:
        raise ValueError("Unexpected OpenRocket binary")
    write_properties(work / "inputs.properties")
    (work / "logger.xml").write_text('<configuration><root level="OFF"/></configuration>\n')
    subprocess.run(
        ["javac", "-encoding", "UTF-8", "-cp", str(jar), "-d", str(work), str(HERE / "OpenRocket41.java")],
        check=True,
    )
    subprocess.run(
        [
            "java",
            "-Djava.awt.headless=true",
            "-Duser.home=" + str(work / "or-home"),
            "-Dlogback.configurationFile=" + str(work / "logger.xml"),
            "-Duser.language=en",
            "-cp",
            os.pathsep.join((str(work), str(jar))),
            "OpenRocket41",
            str(work / "inputs.properties"),
            str(work / "or"),
            *(f"{name}/{v}" for name, vs in OR_VARIANTS.items() for v in vs),
        ],
        check=True,
    )
    (work / "rp").mkdir()
    subprocess.run([str(rocketpy), str(HERE / "rocketpy41.py"), str(work / "rp"), *RP_VARIANTS], check=True)


def angle_audit(t, alpha_deg, selected, deploy, states):
    """Independent vector check. Speed cuts are descriptive, never used for scoring."""
    enu, axis = np.split(np.asarray(states), 2, axis=1)
    relative = enu - np.array([*wind(), 0.0])
    air = np.linalg.norm(relative, axis=1)
    angle = np.rad2deg(
        np.arctan2(np.linalg.norm(np.cross(axis, relative), axis=1), np.sum(axis * relative, axis=1))
    )
    peak = np.flatnonzero(selected)[np.argmax(alpha_deg[selected])]
    before = np.flatnonzero(t < deploy)[-1]
    if (
        not np.all(np.isfinite(angle[selected]))
        or not np.isfinite(angle[before])
        or np.min(air[selected]) <= 0
    ):
        raise ValueError("Missing ENU state in the ascent audit")

    def frame(i):
        return dict(
            time_s=float(t[i]),
            angle_deg=float(alpha_deg[i]),
            air_m_s=float(air[i]),
            vertical_m_s=float(enu[i, 2]),
        )

    return dict(
        samples=int(np.sum(selected)),
        peak=frame(peak),
        pre_deploy=frame(before),
        last_ascent=frame(np.flatnonzero(selected)[-1]),
        max_vector_error_deg=float(np.max(np.abs(alpha_deg[selected] - angle[selected]))),
        min_air_m_s=float(np.min(air[selected])),
        max_alpha_deg_above_air_speed={
            str(v): float(np.max(alpha_deg[selected & (air >= v)])) if np.any(selected & (air >= v)) else None
            for v in (5, 10)
        },
    )


def measure(
    t,
    z,
    x,
    y,
    speed,
    alpha_deg,
    roll,
    *,
    audit,
    start,
    exit_speed,
    peak,
    peak_t,
    deploy,
    land,
    tumble=None,
    states=None,
):
    """Scalar values and comparable samples on this engine's own clock."""
    t, z, x, y, speed, alpha_deg, roll = (
        np.asarray(v, dtype=float) for v in (t, z, x, y, speed, alpha_deg, roll)
    )
    if not np.isfinite([t, z, x, y, speed]).all() or np.min(np.diff(t)) <= 0:
        raise ValueError("Non-monotone or incomplete trajectory")
    primary = exit_speed is not None
    use = (t >= start) if not primary else np.ones_like(t, dtype=bool)
    if not math.isclose(t[-1], land, abs_tol=1e-5):
        raise ValueError("Missing ground contact")
    active = (t > start) & (t < min(peak_t, deploy))
    angle = active & np.isfinite(alpha_deg)
    spin = active & np.isfinite(roll)
    if tumble is not None:
        angle &= t < tumble
        spin &= t < tumble
    if not np.any(angle) or not np.any(spin):
        raise ValueError("No free-ascent attitude samples")
    if np.any(~spin[np.flatnonzero(spin)[0] : np.flatnonzero(spin)[-1] + 1]):
        raise ValueError("Non-contiguous attitude record")
    if states is not None:
        audit["angle_check"] = angle_audit(t, alpha_deg, angle, deploy, states)
    metrics = dict(
        rail_m_s=exit_speed,
        peak_m=peak,
        peak_s=peak_t,
        max_speed_m_s=float(np.max(speed[use])),
        max_alpha_deg=float(np.max(alpha_deg[angle])) if np.array_equal(angle, active) else None,
        east_m=float(x[-1]),
        north_m=float(y[-1]),
        landing_s=land,
        deployment_s=deploy,
        free_start_s=start,
    )
    audit.update(
        primary=primary,
        altitude_at_contact_m=float(z[-1]),
        valid_angle_end_s=float(t[angle][-1]),
        partial_max_alpha_deg=float(np.max(alpha_deg[angle])) if metrics["max_alpha_deg"] is None else None,
        tumble_s=tumble,
    )
    return dict(metrics=metrics, audit=audit), np.column_stack(
        [t[spin], roll[spin], z[spin], speed[spin], alpha_deg[spin]]
    )


def rfs(name, mode):
    data, metadata = rfs_run(name, mode)
    vehicles = [data, *data.get("boosters", ())]
    result = []
    for number, item in enumerate(vehicles):
        if item["status"] != "landed":
            raise ValueError("RFS did not land")
        b = item["samples"]
        meta = dict(metadata)
        stats = item.get("summary", item)
        t = [r["time_s"] for r in b]
        if not number:
            start = next(e["time_s"] for e in item["events"] if e["event"] == "rail_exit")
            rail = stats["rail_exit_speed_m_s"]
            meta["h0_m"] = stats["launch_cg_height_m"]
        else:
            start = item["release_time_s"]
            rail = None
            meta.pop("cp_m")
            meta.pop("cna")
        if name == "serial":
            release = data["stage_history"][0]["separation_time_s"]
            meta["separation_s"] = release
            meta["separation_z_m"] = float(np.interp(release, t, [r["altitude_m"] for r in b]))
        meta["initial"] = [b[0][k] for k in ("mass_kg", "cg_m", "inertia_x_kg_m2", "inertia_z_kg_m2")]
        meta["impulse_ns"] = metadata["impulse_ns"] * (2 if name == "serial" and not number else 1)
        fields = (
            "velocity_east_m_s",
            "velocity_north_m_s",
            "velocity_m_s",
            "axis_east",
            "axis_north",
            "axis_up",
        )
        states = [[r[k] for k in fields] for r in b] if mode == "matched" else None
        result.append(
            measure(
                t,
                *([r[k] for r in b] for k in ("altitude_m", "east_m", "north_m", "speed_m_s")),
                [alpha(r) for r in b],
                [r["omega_z_rad_s"] for r in b],
                audit=meta,
                start=start,
                exit_speed=rail,
                peak=stats["apogee_m"],
                peak_t=stats["apogee_time_s"],
                deploy=stats["deployment_time_s"],
                land=t[-1],
                states=states,
            )
        )
    return result


def read_csv(path):
    return np.genfromtxt(path, delimiter=",", names=True, encoding="ascii")


def external_row(a, audit, mode, **kwargs):
    states = (
        np.column_stack([a[k] for k in ("vx", "vy", "vz", "ax", "ay", "az")]) if mode == "matched" else None
    )
    return measure(
        a["time"],
        a["z"],
        a["east"],
        a["north"],
        a["speed"],
        np.rad2deg(a["alpha_rad"]),
        a["roll"],
        audit=audit,
        states=states,
        **kwargs,
    )


def openrocket(work, name, mode):
    path = work / "or" / (name + "-" + mode)
    data = []
    for number in range(2 if name == "serial" else 1):
        with (path / f"{number}-events.csv").open() as f:
            events = {row["event"]: float(row["time"]) for row in csv.DictReader(f)}
        a = read_csv(path / f"{number}.csv")
        start = events["STAGE_SEPARATION" if number else "LAUNCHROD"]
        rail = None if number else float((path / "rail.txt").read_text())
        own = a["time"] >= start if number else np.ones(len(a), dtype=bool)
        first = a[own][0]
        peak = a[own][np.argmax(a["z"][own])]
        audit = dict(
            branch=number,
            initial=[float(first[k]) for k in ("mass", "cg", "i", "k")],
            peak_event_s=events["APOGEE"],
            warnings=(path / "warnings.txt").read_text().strip(),
            guide_enu_and_length=json.loads((path / "guide.txt").read_text()),
        )
        if name == "serial":
            sep = events["STAGE_SEPARATION"]
            audit.update(separation_s=sep, separation_z_m=float(np.interp(sep, a["time"], a["z"])))
        # Audit the actual coefficients after leaving the rail (or separation).
        c = a[(a["time"] > start) & np.isfinite(a["cp"]) & (a["alpha_rad"] > 1e-5)][0]
        audit["first_free_cp_m"] = float(c["cp"])
        audit["first_free_cn_over_alpha"] = float(c["cn"] / c["alpha_rad"])
        audit["first_free_axial_cd"] = float(c["ca"])
        if number:
            # OR reports the booster CG from the common nose, RFS from its own.
            audit["initial"][1] -= P["length_m"]
        data.append(
            external_row(
                a,
                audit,
                mode,
                start=start,
                exit_speed=rail,
                peak=float(peak["z"]),
                peak_t=float(peak["time"]),
                deploy=events["RECOVERY_DEVICE_DEPLOYMENT"],
                land=events["GROUND_HIT"],
                tumble=events.get("TUMBLE"),
            )
        )
    return data


def rocketpy(work, name, mode):
    path = work / "rp" / (name + "-" + mode)
    a = read_csv(path / "0.csv")
    audit = json.loads((path / "audit.json").read_bytes())
    audit["initial"] = audit["moments"]["initial"]
    return [
        external_row(
            a,
            audit,
            mode,
            start=audit["rail_s"],
            exit_speed=audit["rail_m_s"],
            peak=audit["apogee_m"],
            peak_t=audit["peak_s"],
            deploy=audit["deployment_s"],
            land=audit["landing_s"],
        )
    ]


def check_inputs(records):
    for key, rec in records.items():
        source, name, mode, branch = key.split("/")
        if mode != "matched":
            continue
        a = rec["audit"]
        if branch == "booster":
            want = records["RFS/serial/matched/booster"]["audit"]["initial"]
            cp = P["length_m"] + P["stage_cp_fraction"] * P["stage_length_m"]
        else:
            want = initial(name == "serial")
            cna, cp = polar(name == "serial")
            measured = a.get("cna", a.get("first_free_cn_over_alpha"))
            if abs(cna - measured) > 1e-8:
                raise ValueError(f"Normal slope mismatch: {key} {measured}")
        if not np.allclose(a["initial"], want, rtol=1e-9, atol=1e-11):
            raise ValueError(f"Mass/CG/inertia mismatch: {key} {a['initial']} != {want}")
        if "cp_m" in a or "first_free_cp_m" in a:
            if abs(a.get("cp_m", a.get("first_free_cp_m")) - cp) > 1e-8:
                raise ValueError(f"Pressure center mismatch: {key}")
        if source == "OR":
            theta = math.radians(P["rail_tilt_deg"])
            az = math.radians(P["rail_azimuth_deg"])
            guide = [
                math.sin(theta) * math.sin(az),
                math.sin(theta) * math.cos(az),
                math.cos(theta),
                P["rail_length_m"],
            ]
            if not np.allclose(a["guide_enu_and_length"], guide, atol=1.0e-9, rtol=0):
                raise ValueError(f"Incorrect guide: {a['guide_enu_and_length']}")
            if a["first_free_axial_cd"] != P["drag_coefficient"]:
                raise ValueError("OR axial drag mismatch")


def grid(lo, hi):
    # Keep exactly the same 50 ms grid across engines, trimming endpoint
    # values that differ by even one ULP. Never extend the measured window.
    gap = P["curve_compare_s"]
    domain = np.arange(math.floor(lo / gap), math.ceil(hi / gap) + 1) * gap
    return domain[(domain >= lo) & (domain <= hi)]


def roll_difference(a, b):
    lo = max(a[0, 0], b[0, 0])
    hi = min(a[-1, 0], b[-1, 0])
    if hi <= lo:
        raise ValueError("Empty angular window")
    t = grid(lo, hi)
    if not len(t) or t[0] < lo or t[-1] > hi:
        raise ValueError("Cannot extrapolate angular rates")
    av, bv = (np.interp(t, v[:, 0], v[:, 1]) for v in (a, b))
    error = av - bv
    return dict(
        roll_rmse_rad_s=float(np.sqrt(np.mean(error * error))),
        roll_max_abs_rad_s=float(np.max(np.abs(error))),
        samples=len(t),
        begin_s=float(t[0]),
        end_s=float(t[-1]),
    )


def differences(records, traces):
    results = {}
    for key, rec in records.items():
        _, name, _, branch = key.split("/")
        primary = f"RFS/{name}/matched/{branch}"
        if key == primary:
            continue
        raw = records[primary]["metrics"]
        other = rec["metrics"]
        pairs = {k: raw[k] - other[k] if None not in (raw[k], other[k]) else None for k in raw}
        pairs.update(roll_difference(traces[primary], traces[key]))
        pairs["landing_distance_m"] = math.hypot(pairs["east_m"], pairs["north_m"])
        for k in ("rail_m_s", "peak_m", "max_speed_m_s"):
            pairs[k + "_pct"] = 100 * pairs[k] / other[k] if other[k] else None
        results[key] = pairs
    return results


def measure_all(work):
    records, traces = {}, {}
    for source, runs, fn in (
        ("RFS", RFS_VARIANTS, lambda _, name, v: rfs(name, v)),
        ("OR", OR_VARIANTS, openrocket),
        ("RP", {"single": RP_VARIANTS}, rocketpy),
    ):
        for name, variants in runs.items():
            for mode in variants:
                branches = fn(work, name, mode)
                if len(branches) != (2 if name == "serial" else 1):
                    raise ValueError(f"Missing branch: {source}/{name}/{mode}")
                for i, (record, trace) in enumerate(branches):
                    key = "/".join([source, name, mode, "booster" if i else "main"])
                    records[key] = record
                    traces[key] = trace
    check_inputs(records)
    return dict(records=records, differences=differences(records, traces)), traces


def save_traces(out, traces):
    with out.open("x", encoding="ascii", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["run", "time_s", "roll_rad_s", "altitude_m", "speed_m_s", "alpha_deg"])
        for key, values in traces.items():
            if "/matched/" not in key:
                continue
            t = values[:, 0]
            times = grid(t[0], t[-1])
            columns = [np.interp(times, t, v) for v in values[:, 1:].T]
            for row in zip(times, *columns, strict=True):
                writer.writerow([key, *(f"{value:.12g}" for value in row)])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--jar", type=Path, required=True)
    parser.add_argument("--rocketpy", type=Path, required=True)
    args = parser.parse_args()
    if platform.python_version_tuple()[:2] != ("3", "12"):
        parser.error("Use the 3.12 project environment")
    check_freeze()
    source_hash = fingerprint()
    started = datetime.now(timezone.utc).isoformat()
    work = args.work.resolve()
    work.mkdir(parents=True)
    engine_runs(args.jar, args.rocketpy, work)
    report, traces = measure_all(work)
    if fingerprint() != source_hash:
        raise ValueError("RFS sources changed while running")
    json_dump(work / "observations.json", report)
    save_traces(work / "curves.csv", traces)
    json_dump(
        work / "run.json",
        {
            "started_utc": started,
            "finished_utc": datetime.now(timezone.utc).isoformat(),
            "platform": platform.platform(),
            "python": platform.python_version(),
            "rfs_solver_sha256": source_hash,
            "numpy": version("numpy"),
            "scipy": version("scipy"),
            "java": subprocess.check_output(
                ["java", "-version"], stderr=subprocess.STDOUT, text=True
            ).splitlines()[0],
            "jar_sha256": P["jar_sha256"],
            "rocketpy": P["rocketpy_version"],
            "freeze_sha256": digest(HERE / "frozen.json"),
            "sha256": {name: digest(work / name) for name in ("observations.json", "curves.csv")},
        },
    )
    for k, d in report["differences"].items():
        if "/matched/" in k:
            print(k, d)


if __name__ == "__main__":
    main()
