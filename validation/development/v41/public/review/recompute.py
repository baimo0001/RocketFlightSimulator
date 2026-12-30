"""Re-run post-score DOFPro sensitivity analysis, preserving the primary archive."""

import argparse
import csv
from hashlib import sha256
import json
from math import fsum
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from urllib.request import urlopen

import numpy as np

os.environ["NEBULA_PURE_PYTHON"] = "1"

from validation.development.v41.public import compare as study
from .instruments import body_integral, check, gnss, raven, slcf
from .summary import summarise

HERE = Path(__file__).resolve().parent
DIGEST = "6227d5161350e795d275be1b8c2d12bc"


def file_digest(path):
    return sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def additional(cache, sources, fetch):
    files = {}
    for item in [sources["old_index"], *sources["files"]]:
        url = item["url"]
        name = url.rsplit("/", 1)[1]
        path = cache / name
        download = fetch and not path.exists()
        if download:
            with urlopen(url, timeout=60) as stream:
                data = stream.read(item["size"] + 1)
        else:
            data = path.read_bytes()
        check(sha256(data).hexdigest() == item["sha256"], f"Source changed: {name}")
        if download:
            with path.open("xb") as output:
                output.write(data)
        files[name] = path
    return files


def meteorology(index):
    mapping = {}
    for line in index.read_text(encoding="utf-8").splitlines():
        if not line.startswith(("14-Dec-17", "30-Jun-17")):
            continue
        date, _, _, motor, number, temperature, rh, wind = (
            x.strip() for x in line.split("|")
        )
        if motor not in ("E12-6", "Aerotech G69N-P"):
            continue
        site = "G69" if "G69" in motor else "TopShot"
        key = (site, int(number))
        check(key not in mapping, "Repeated dated record")
        mapping[key] = dict(
            weather_date="2017-06-30" if date == "30-Jun-17" else "2017-12-14",
            temperature_f=float(temperature),
            humidity_pct=float(rh.rstrip("%")),
            wind_value=float(wind),
        )
    check(len(mapping) == 12, "Expected six flights in each dated block")
    return mapping


# Elapsed times on the RFS trigger clock, as in the pre-existing diagnostic.
EARLY = (0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 5.0)


def early(times, columns, trigger):
    check(
        times[0] <= trigger + min(EARLY) and times[-1] >= trigger + max(EARLY),
        "Diagnostic interpolation outside valid domain",
    )
    return [
        dict(
            after_trigger_s=t,
            after_ignition_s=trigger + t,
            **{
                k: round(float(np.interp(trigger + t, times, values)), 9)
                for k, values in columns.items()
            },
        )
        for t in EARLY
    ]


def openrocket(jar, ork):
    # The caller has verified the JAR and ORK against the primary manifest.
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        logger = work / "logger.xml"
        logger.write_text(
            '<configuration><root level="OFF"/></configuration>\n', encoding="ascii"
        )
        subprocess.run(
            [
                "javac",
                "-encoding",
                "UTF-8",
                "-cp",
                str(jar),
                "-d",
                tmp,
                str(HERE / "ReviewG69.java"),
            ],
            check=True,
        )
        subprocess.run(
            [
                "java",
                "-Djava.awt.headless=true",
                "-Duser.home=" + str(work / "home"),
                "-Dlogback.configurationFile=" + str(logger),
                "-Duser.language=en",
                "-cp",
                os.pathsep.join((tmp, str(jar))),
                "ReviewG69",
                str(ork),
                tmp,
            ],
            check=True,
        )
        observations = {}
        traces = {}
        for name in ("file", "June", "October"):
            with (work / (name + "-summary.tsv")).open(encoding="utf-8") as f:
                row = dict(csv.reader(f, delimiter="\t"))
            check(
                row["digest"] == DIGEST and row["group"] == name, "Incorrect ORK motor"
            )
            check(
                row["airframe_load_warnings"] == row["warnings"] == "Messages[]",
                "OpenRocket import or simulation warning",
            )
            keys = (
                "temperature_k",
                "pressure_pa",
                "wind_m_s",
                "wind_std_m_s",
                "diameter_m",
                "rod_m",
                "tilt_rad",
                "mass_kg",
                "cg_m",
                "inertia_kg_m2",
                "motor_wet_kg",
                "motor_dry_kg",
                "impulse_Ns",
                "rail_speed_m_s",
                "max_speed_m_s",
                "peak_m",
                "peak_s",
                "BURNOUT_s",
                "RECOVERY_DEVICE_DEPLOYMENT_s",
            )
            # Keep nine decimal places to suppress JVM summation-order roundoff.
            record = {
                k: round(float(row[k]), 13 if k in ("mass_kg", "cg_m") else 9)
                for k in keys
            }
            record["tumble_s"] = (
                round(float(row["TUMBLE_s"]), 9) if "TUMBLE_s" in row else None
            )
            observations[name] = record
            if name != "file":
                traces[name] = np.genfromtxt(
                    work / (name + "-details.csv"), delimiter=",", names=True
                )
        return observations, traces


def simulate(p, *, trace=None, origin=None):
    motor = study.build_motor(p)
    data = study.simulate(p, motor, ascent_only=True)
    check(
        data["status"] == "apogee" and data["calc_path"] == "python",
        "Expected the Python reference ascent",
    )
    s = data["summary"]
    if trace is not None:
        samples = data["samples"]
        trace.extend(
            early(
                [r["time_s"] for r in samples],
                {
                    key: [r[field] for r in samples]
                    for key, field in (
                        ("altitude_m", "altitude_m"),
                        ("velocity_m_s", "velocity_m_s"),
                        ("axial_cd", "signed_axial"),
                    )
                },
                origin,
            )
        )
    return dict(
        peak_m=s["apogee_m"],
        peak_s=s["apogee_time_s"],
        max_speed_m_s=s["max_speed_m_s"],
        max_alpha_deg=s["max_alpha_deg"],
        warnings=data["warnings"],
    )


def baseline_g69(p):
    motor = study.build_motor(p)
    data = study.simulate(p, motor, ascent_only=True)
    channels, origin, _, _ = study.simulation_channels(data)
    initial = data["samples"][0]
    curve = p["motor"]["curve"]
    integral = fsum(
        (y1 + y2) * (t2 - t1) / 2
        for (t1, y1), (t2, y2) in zip(curve, curve[1:], strict=False)
    )
    check(abs(integral - motor.total_impulse_ns) < 1e-9, "Curve integral mismatch")
    return dict(
        trapezoid_ns=integral,
        simulation_trigger_s=origin,
        effective_burn_s=motor.effective_burn_time,
        curve_s=motor.duration,
        thrust_impulse_ns=motor.total_impulse_ns,
        wet_kg=motor.propellant_mass_kg + p["motor"]["dry_mass_kg"],
        remaining_kg=p["motor"]["dry_mass_kg"],
        max_thrust_n=max(motor.thrust),
        mass_kg=initial["mass_kg"],
        cg_m=initial["cg_m"],
        axial_0_to_2_body_integral_m_s=body_integral(
            channels["time_s"] - origin, channels["specific_force_z_m_s2"]
        ),
    )


def sensitivity(p, row, record, weather):
    number = (
        int(row["file"].split("_")[3])
        if row["airframe"] == "G69"
        else int(row["file"].rsplit("_", 1)[1].split(".")[0])
    )
    row.update(weather[row["airframe"], number])
    p["launch"]["temperature_k"] = (row["temperature_f"] - 32) * 5 / 9 + 273.15
    row["temperature_only_m"] = simulate(p)["peak_m"]
    p["wind"]["speed_m_s"] = row["wind_value"] * 0.44704
    met = simulate(p)
    row.update(
        weather_mph_m=met["peak_m"],
        weather_max_alpha_deg=met["max_alpha_deg"],
        weather_warnings=met["warnings"],
    )
    p["launch"]["ground_pressure_pa"] = record["first_pressure_pa"]
    row["weather_and_logged_pressure_m"] = simulate(p)["peak_m"]
    p["launch"]["ground_pressure_pa"] = None
    p["wind"]["speed_m_s"] = row["wind_value"]
    row["weather_ms_m"] = simulate(p)["peak_m"]


def evaluate(directory, jar, cache, fetch=False):
    sources = json.loads((HERE / "sources.json").read_bytes())
    check(
        file_digest(study.HERE / "results.json") == sources["primary_results_sha256"],
        "Changed primary archive",
    )
    check(
        file_digest(study.HERE / "manifest.json") == sources["primary_manifest_sha256"],
        "Changed primary inputs",
    )
    primary = json.loads((study.HERE / "results.json").read_bytes())
    frames, motors, _ = study.inputs(directory, jar, fetch)
    check(DIGEST in motors, "No G69N motor")
    extra = additional(cache, sources, fetch)
    weather = meteorology(extra["FlightData.md.html"])
    or_out, or_traces = openrocket(jar, directory / "MiniDX3MinDiamWAvionics.ork")
    geometry = {}
    plume_cases = {}
    rows = []
    for original in primary["records"]:
        if original.get("sensor") != "Raven" or "excluded" in original:
            continue
        name, airframe = original["file"], original["airframe"]
        p, _ = study.project(name, frames, motors)
        key = sha256(json.dumps(p, sort_keys=True).encode()).hexdigest()
        check(key == original["project_sha256"], f"Initial project changed for {name}")
        if key not in plume_cases:
            baseline = simulate(p)
            check(
                abs(baseline["peak_m"] - original["predicted_m"]) < 1e-7,
                f"Baseline changed for {name}",
            )
            p["body"]["powered_base_diameter_m"] = 0.0
            plume_cases[key] = simulate(p)
            p, _ = study.project(name, frames, motors)
        row = dict(
            file=name,
            airframe=airframe,
            observed_m=original["observed_m"],
            primary_m=original["predicted_m"],
            proxy_diameter_m=p["body"]["powered_base_diameter_m"],
            default_plume_m=plume_cases[key]["peak_m"],
        )
        rows.append(row)
        if airframe == "G69":
            batch = "June" if "JUN" in name else "October"
            row.update(raven(directory / name, original))
            row.update(slcf(extra[name.split("_FIP")[0] + ".pf2"], row["observed_m"]))
            row["openrocket_m"] = or_out[batch]["peak_m"]
            if batch not in geometry:
                ref = baseline_g69(p)
                check(
                    abs(ref["mass_kg"] - or_out[batch]["mass_kg"]) < 1e-10
                    and abs(ref["cg_m"] - or_out[batch]["cg_m"]) < 1e-10,
                    "Disagreement on initial mass or CG",
                )
                p["body"]["diameter_m"] = or_out[batch]["diameter_m"]
                actual = simulate(p)
                p["body"]["powered_base_diameter_m"] = 0.0
                trace = []
                origin = ref["simulation_trigger_s"]
                together = simulate(p, trace=trace, origin=origin)
                or_data = or_traces[batch]
                geometry[batch] = dict(
                    reference=ref,
                    ork_diameter_only_m=actual["peak_m"],
                    default_plume_and_ork_diameter_m=together["peak_m"],
                    rfs_default_and_ork_samples=trace,
                    openrocket_samples=early(
                        or_data["time_s"],
                        {
                            key: or_data[key]
                            for key in ("altitude_m", "velocity_m_s", "axial_cd")
                        },
                        origin,
                    ),
                )
                p, _ = study.project(name, frames, motors)
            if batch == "October":
                continue
        if airframe == "TopShot" and "TopShot" not in geometry:
            cg = float(
                frames[study.MODELS[airframe][0]].findtext(".//stage/overridecg")
            )
            p["body"]["parts"][0]["position_m"] = cg
            geometry["TopShot"] = dict(
                ork_cg_m=cg, ork_cg_only_peak_m=simulate(p)["peak_m"]
            )
            p, _ = study.project(name, frames, motors)
        if airframe in ("G69", "TopShot"):
            sensitivity(p, row, original, weather)
    check(len(rows) == 27, "Missing primary flights")
    return dict(
        summary=summarise(rows),
        records=rows,
        geometry=geometry,
        openrocket=or_out,
        gnss=gnss([p for p in extra.values() if p.suffix == ".TXT"]),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="Cache for the 40 primary files")
    parser.add_argument("jar", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--extra-cache",
        type=Path,
        help="Cache for the supplementary index and 15 files",
    )
    parser.add_argument(
        "--fetch", action="store_true", help="Fetch only missing, hash-locked inputs"
    )
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    cache = args.extra_cache or (args.directory / "review")
    cache.mkdir(parents=True, exist_ok=True)
    if args.output.exists():
        parser.error("Choose a new output filename")
    report = evaluate(args.directory, args.jar, cache, args.fetch)
    content = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False)
    with args.output.open("x", encoding="utf-8") as out:
        out.write(content + "\n")
    print(report["summary"])
