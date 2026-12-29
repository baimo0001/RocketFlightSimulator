"""Replay the preregistered DOFPro sample. No tuning and no distribution of logs."""

import argparse
from collections import defaultdict
import csv
import hashlib
import json
import math
from pathlib import Path
from statistics import median
import subprocess
from urllib.request import urlopen

import numpy as np

from rocket.flight import simulate
from rocket.flight_log import simulation_channels, FORCES
from rocket.atmosphere import G0
from rocket.motor import build_motor
from rocket.ork_import import ROUGHNESS, read_document
from rocket.project import default_project

HERE = Path(__file__).resolve().parent
MODELS = {
    "Emerald": ("Estes_Emerald_Streak", 0.07061, 12.4, 0.028),
    "TopShot": ("Estes_Top_Shot_Avionics", 0.1955, 26.0, 0.042),
    "G69": ("MiniDX3MinDiamWAvionics", 0.34471, 20.0, 0.04064),
    "20191115": ("StandardMiniDX3WAvionics", 0.33355, 19.0, 1.61 * 0.0254),
}


def inputs(directory, jar, fetch):
    manifest = json.loads((HERE / "manifest.json").read_bytes())
    if hashlib.sha256(jar.read_bytes()).hexdigest() != manifest["jar_sha256"]:
        raise ValueError("Expected the archived OpenRocket 24.12 JAR")
    logs, projects = [], {}
    for item in manifest["files"]:
        url = item["url"]
        path = directory / url.rsplit("/", 1)[1]
        download = fetch and not path.exists()
        if download:
            with urlopen(url, timeout=45) as stream:
                data = stream.read(24000000)
        else:
            data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise ValueError(f"Changed data: {path.name}")
        if download:
            with path.open("xb") as out:
                out.write(data)
        if path.suffix == ".ork":
            projects[path.stem] = read_document(path)[0]
        else:
            logs.append(path)
    digests = sorted(
        {m.findtext("digest") for r in projects.values() for m in r.findall(".//motor")}
    )
    lines = subprocess.check_output(
        [
            "java",
            "-Djava.awt.headless=true",
            "-cp",
            jar,
            HERE / "MotorInputs.java",
            *digests,
        ],
        text=True,
    )
    motors = {}
    for line in lines.splitlines():
        if line.split("\t")[0] not in digests:
            continue
        key, wet, dry, length, diameter, t, f = line.split("\t")
        motors[key] = dict(
            length_m=float(length),
            diameter_m=float(diameter),
            dry_mass_kg=float(dry),
            propellant_mass_kg=float(wet) - float(dry),
            curve=list(map(list, zip(json.loads(t), json.loads(f), strict=True))),
        )
    return projects, motors, logs


def fins(body, root, length):
    node = root.find(".//trapezoidfinset")
    if node is None:
        node = root.find(".//freeformfinset")
        points = [
            (float(r.get("x")), float(r.get("y")))
            for r in node.findall("finpoints/point")
        ]
        (sweep, span), (tip_x, _) = sorted(sorted(points, key=lambda a: -a[1])[:2])
        tip, chord = tip_x - sweep, points[-1][0]
    else:
        sweep, span, tip, chord = (
            float(node.findtext(k))
            for k in ("sweeplength", "height", "tipchord", "rootchord")
        )
    x = float(node.findtext("position"))
    if node.find("position").get("type") == "top":
        x += length - float(
            root.findall(".//stage/subcomponents/bodytube")[-1].findtext("length")
        )
    else:
        x += length - chord
    body.update(
        fin_count=int(node.findtext("fincount")),
        fin_root_m=chord,
        fin_tip_m=tip,
        fin_span_m=span,
        fin_sweep_m=sweep,
        fin_position_m=x,
        fin_thickness_m=float(node.findtext("thickness")),
        fin_profile=node.findtext("crosssection"),
    )


def project(name, projects, motors):
    design, mass, cg, diameter = MODELS[name.split("_")[0]]
    root = projects[design]
    p = default_project()
    b = p["body"]
    tubes = root.findall(".//stage/subcomponents/bodytube")
    nose = float(root.findtext(".//nosecone/length"))
    length = nose + sum(float(t.findtext("length")) for t in tubes)
    finish = max(tubes, key=lambda t: float(t.findtext("length"))).findtext("finish")
    b.update(
        length_m=length,
        diameter_m=diameter,
        nose_shape="parabolic",
        nose_length_m=nose,
        parts=[
            dict(
                name="Airframe",
                mass_kg=mass,
                position_m=cg * 0.0254,
                radius_m=diameter / 2,
                length_m=length,
            )
        ],
        drag_model="geometry",
        drag_scale=1.0,
        surface_roughness_m=ROUGHNESS[finish],
    )
    fins(b, root, length)
    lug = root.find(".//launchlug")
    if lug is not None:
        radius = float(lug.findtext("radius"))
        b.update(
            launch_lug_count=1,
            launch_lug_outer_diameter_m=2 * radius,
            launch_lug_inner_diameter_m=2 * (radius - float(lug.findtext("thickness"))),
            launch_lug_length_m=float(lug.findtext("length")),
        )
    if "Emerald" in name:
        choice = "D13W" if "D13" in name else "C6"
        manufacturer = (
            "Quest" if "QC6" in name else "Estes" if choice == "C6" else "AeroTech"
        )
        delay = 10.0 if choice == "D13W" else 7.0 if "C6-7" in name else 5.0
        temp, mph = 59.0, 0.0
    elif "TopShot" in name:
        manufacturer, choice, delay, temp, mph = "Estes", "E12", 6.0, 40.0, 3.0
    elif "G69" in name:
        manufacturer, choice, delay, temp, mph = (
            "AeroTech",
            "G69N",
            None,
            68.0 if "JUN" in name else 59.0,
            0.0,
        )
    else:
        manufacturer, choice, delay, temp, mph = "AeroTech", "F67W", 9.0, 65.0, 1.0
    (motor,) = [
        m
        for m in root.findall(".//motor")
        if m.findtext("designation") == choice
        and m.findtext("manufacturer") == manufacturer
        and m.findtext("delay") == ("none" if delay is None else str(delay))
    ]
    record = motors[motor.findtext("digest")]
    b["powered_base_diameter_m"] = record["diameter_m"]
    mount = root.find(".//motormount")
    end = length + float(mount.findtext("overhang"))
    tube = root.find(".//innertube[motormount]")
    if tube is not None:
        end += float(tube.findtext("position"))
        if tube.find("position").get("type") == "top":
            end += float(tube.findtext("length")) - float(tubes[-1].findtext("length"))
    pos = end - record["length_m"] / 2
    p["motor"].update(
        **record, position_m=pos, propellant_position_m=pos, ejection_delay_s=delay
    )
    p["launch"].update(
        temperature_k=(temp - 32) * 5 / 9 + 273.15, rail_length_m=1.0, rail_tilt_deg=0.0
    )
    p["wind"].update(mode="constant", speed_m_s=mph * 0.44704)
    p["recovery"].update(
        mode="apogee" if delay is None else "motor_delay",
        delay_s=0.0,
        area_m2=math.pi * float(root.findtext(".//parachute/diameter")) ** 2 / 4,
        drag_coefficient=0.75,
    )
    p.update(name=design, rigid_body={})
    p["solver"].update(method="LSODA", rtol=1.0e-9, atol=1.0e-11, output_step_s=0.005)
    return p, manufacturer + " " + choice


def peak(rows):
    t, h = np.asarray(rows, float).T
    if len(t) < 5 or not np.all(np.isfinite([t, h])) or np.any(np.diff(t) <= 0.0):
        raise ValueError("invalid height series")
    filtered = np.median(np.lib.stride_tricks.sliding_window_view(h, 5), axis=-1)
    i = int(np.argmax(filtered)) + 2
    if (
        i <= 2
        or filtered[i - 2] <= 0.0
        or t[-1] < t[i] + 1.0
        or h[-1] >= filtered[i - 2]
    ):
        raise ValueError("peak not bracketed")
    return float(filtered[i - 2]), float(t[i]), float(max(h))


def raven(path, simulated):
    accelerations, heights, pressure = [], [], None
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream)
        columns = next(reader)
        ia, ih, ip = [
            columns.index(k)
            for k in ("Axial Accel (Gs)", "[Altitude (Baro-Ft-AGL)]", "Baro (Atm)")
        ]
        for row in reader:
            if not row:
                continue
            if pressure is None and row[ip]:
                pressure = float(row[ip]) * 101325
            if row[ia]:
                accelerations.append((float(row[ia - 1]), float(row[ia])))
            # Raven FIP omits one bILBA field when a shorter channel runs out.
            # Require both barometric clocks and the pressure clock to agree.
            if row[ip]:
                pos = ih + len(row) - len(columns)
                if (
                    len(row) not in (47, 48)
                    or row[pos - 1] != row[ip - 1]
                    or row[pos + 2] != row[ip - 1]
                    or not row[pos + 1].startswith("b")
                ):
                    raise ValueError("unexpected FIP barometric column layout")
                heights.append((float(row[pos - 1]), float(row[pos]) * 0.3048))
    accel_t, accel_g = np.array(accelerations).T
    if not np.isfinite([accel_t, accel_g]).all() or np.any(np.diff(accel_t) <= 0):
        raise ValueError("invalid acceleration clock or value")
    index = next(
        (
            i
            for i in range(len(accelerations) - 2)
            if all(value > 2.0 for _, value in accelerations[i : i + 3])
        ),
        None,
    )
    start = None if index is None else accelerations[index][0]
    base = [h for t, h in heights if start is not None and t < start]
    offset = median(base) if len(base) >= 5 else 0.0
    height, time, raw = peak([(t, h - offset) for t, h in heights])
    errors = {}
    if start is not None and index and simulated:
        sim_t, sim_a, rail, stop, peak_s = simulated
        relative = accel_t - start
        keep = (relative >= rail) & (relative < min(time - start, stop))
        errors.update(
            measured_peak_after_trigger_s=time - start,
            peak_time_error_s=peak_s - (time - start),
            axial_n=int(keep.sum()),
            pad_axial_g=float(np.median(accel_g[:index])),
            max_axial_g=float(accel_g.max()),
        )
        if keep.any():
            residual = np.interp(relative[keep], sim_t, sim_a) - accel_g[keep] * G0
            errors["axial_rmse_m_s2"] = float(np.sqrt(np.mean(residual**2)))
    return dict(
        sensor="Raven",
        observed_m=height,
        raw_m=raw,
        log_peak_s=time,
        **errors,
        start_s=start,
        base_n=len(base),
        height_n=len(heights),
        first_pressure_pa=pressure,
    )


def gps(path):
    points = []
    with path.open("rb") as stream:
        for line in stream:
            if not line.startswith(b"$GPGGA,"):
                continue
            payload, _, check = line[1:].strip().partition(b"*")
            checksum = 0
            for byte in payload:
                checksum ^= byte
            if check != f"{checksum:02X}".encode():
                continue
            row = payload.split(b",")
            if len(row) < 11 or row[6] in (b"", b"0") or row[10] != b"M" or not row[9]:
                continue
            stamp = row[1]
            t = int(stamp[:2]) * 3600 + int(stamp[2:4]) * 60 + float(stamp[4:])
            points.append((t, float(row[9])))
    if len(points) < 10:
        raise ValueError("no usable GGA")
    base = [z for t, z in points if t - points[0][0] < 10.0]
    if len(base) < 10 or max(base) - min(base) > 15.0:
        raise ValueError("unstable GPS baseline")
    offset = median(base)
    height, time, raw = peak([(t, z - offset) for t, z in points])
    if (
        time - points[0][0] < 15.0
        or points[-1][0] - time < 5.0
        or sum(abs(t - time) <= 1.0 for t, _ in points) < 3
    ):
        raise ValueError("GPS peak not bracketed")
    return dict(
        sensor="GGA",
        observed_m=height,
        raw_m=raw,
        height_n=len(points),
        base_n=len(base),
        start_s=None,
        log_peak_s=time - points[0][0],
        baseline_to_end_m=median([z for t, z in points if points[-1][0] - t < 10.0])
        - offset,
    )


def predict(p):
    flight = simulate(p, build_motor(p), ascent_only=True)
    s = flight["summary"]
    if flight["status"] != "apogee" or s["apogee_time_s"] is None:
        raise ValueError("simulation did not reach apogee: " + flight["status"])
    try:
        channels, origin, rail, stop = simulation_channels(flight)
        simulated = (
            channels["time_s"] - origin,
            channels[FORCES[2]],
            rail,
            stop,
            s["apogee_time_s"] - origin,
        )
    except ValueError:
        simulated = None
    return simulated, dict(
        predicted_m=s["apogee_m"],
        predicted_peak_s=s["apogee_time_s"],
        flags=flight["assessment"]["model_flags"],
        warnings=flight["warnings"],
    )


def evaluate(directory, jar, fetch):
    projects, motors, logs = inputs(directory, jar, fetch)
    records = []
    simulations = {}
    for path in sorted(logs):
        row = dict(file=path.name, airframe=path.name.split("_")[0])
        records.append(row)
        if "cato" in path.name.lower():
            row["excluded"] = "motor malfunction (cato)"
            continue
        p, row["motor"] = project(path.name, projects, motors)
        row["project_sha256"] = hashlib.sha256(
            json.dumps(p, sort_keys=True).encode()
        ).hexdigest()
        key = row["project_sha256"]
        if key not in simulations:
            simulations[key] = predict(p)
        simulated, prediction = simulations[key]
        row.update(prediction)
        try:
            row.update(gps(path) if path.suffix == ".TXT" else raven(path, simulated))
        except ValueError as exc:
            row["excluded"] = str(exc)
            continue
        h = row["observed_m"]
        row["signed_pct"] = 100 * (row["predicted_m"] - h) / h
        if row["sensor"] == "Raven":
            p["launch"]["ground_pressure_pa"] = row["first_pressure_pa"]
            row["sensitivity_m"] = predict(p)[1]["predicted_m"]
    groups = defaultdict(list)
    for row in records:
        if "excluded" not in row:
            groups[row["sensor"]].append(row)
            groups[MODELS[row["airframe"]][0]].append(row)
    summary = {}
    for key, rows in groups.items():
        errors = [abs(r["signed_pct"]) for r in rows]
        summary[key] = dict(
            n=len(rows),
            median_abs_pct=median(errors),
            max_abs_pct=max(errors),
            within_10_pct=sum(x <= 10.0 for x in errors),
        )
        if all("sensitivity_m" in r for r in rows):
            summary[key]["sensitivity_median_abs_pct"] = median(
                100 * abs(r["sensitivity_m"] / r["observed_m"] - 1.0) for r in rows
            )
        if all("axial_rmse_m_s2" in r for r in rows):
            summary[key]["median_axial_rmse_m_s2"] = median(
                r["axial_rmse_m_s2"] for r in rows
            )
            summary[key]["median_abs_peak_time_error_s"] = median(
                abs(r["peak_time_error_s"]) for r in rows
            )
    return dict(summary=summary, records=records)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("jar", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--fetch", action="store_true")
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    report = evaluate(args.directory, args.jar, args.fetch)
    with args.output.open("x", encoding="utf8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    print(report["summary"])
