"""Retrospective Green Eggs pressure-altitude check, no model fitting or log backfill."""

import argparse
import ast
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
import math
from pathlib import Path
from urllib.request import urlopen

from rocket import __version__
from rocket.flight import simulate
from rocket.mass import MassModel
from rocket.motor import build_motor, read_eng
from rocket.ork_import import ROUGHNESS, import_ork, number, read_document
from rocket.project import default_project, validate_project

from .observations import evaluate

HERE = Path(__file__).resolve().parent
CONFIG = "src/numericalrocketry/rocket/rocket_config.py"
DESIGN = "data/green_eggs_openrocket_design.ork"
MOTOR = "src/numericalrocketry/motors/estes_c11.eng"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_sources(cache, fetch=False):
    for line in (HERE / "frozen.sha256").read_text().splitlines():
        expected, name = line.split()
        data = (HERE / name).read_bytes().replace(b"\r\n", b"\n")
        require(sha256(data).hexdigest() == expected, "Changed protocol or sources")
    spec = json.loads((HERE / "sources.json").read_bytes())
    for name, item in spec["files"].items():
        path = cache / name
        missing = not path.is_file()
        if missing and fetch:
            url = f"https://raw.githubusercontent.com/boulaetans/numericalrocketry/{spec['commit']}/{name}"
            with urlopen(url, timeout=45) as response:
                data = response.read(item["bytes"] + 1)
        else:
            data = path.read_bytes()
        require(
            len(data) == item["bytes"] and sha256(data).hexdigest() == item["sha256"],
            f"Source mismatch: {name}",
        )
        if missing:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as stream:
                stream.write(data)
    return spec["commit"]


def parts(path):
    # Read the pinned literal table only; never import or execute the external package.
    source = ast.parse(path.read_bytes())
    (table,) = [
        ast.literal_eval(node.value)
        for node in source.body
        if isinstance(node, ast.Assign)
        and any(
            isinstance(t, ast.Name) and t.id == "_DRY_COMPONENTS_RAW"
            for t in node.targets
        )
    ]
    require(
        len(table) == 19
        and math.isclose(sum(r[1] for r in table), 0.130741168, abs_tol=1e-12),
        "Unrecognized mass table",
    )
    return [
        dict(
            name=name,
            mass_kg=mass,
            position_m=start + length / 2,
            length_m=length,
            radius_m=radius,
        )
        for name, mass, start, length, radius, _ in table
    ]


def mapped_body(b, doc, cache):
    nose = doc.find(".//nosecone")
    length = number(nose, "length") + sum(
        number(t, "length") for t in doc.findall(".//stage/subcomponents/bodytube")
    )
    fin = doc.find(".//freeformfinset")
    points = [
        (float(r.get("x")), float(r.get("y"))) for r in fin.findall("finpoints/point")
    ]
    area = (
        abs(
            sum(
                x * y2 - y * x2
                for (x, y), (x2, y2) in zip(
                    points, points[1:] + points[:1], strict=True
                )
            )
        )
        / 2
    )
    sweep, span = points[1]
    chord = points[-1][0]
    equivalent_tip = 2 * area / span - chord
    literal_tip = points[2][0] - sweep
    x0 = length - max(x for x, _ in points)
    require(
        fin.find("position").get("type") == "bottom" and number(fin, "position") == 0,
        "Unrecognized fin location",
    )
    require(
        math.isclose(x0, 0.47117) and math.isclose(length, 0.5715),
        "Unrecognized airframe",
    )
    lug = doc.find(".//launchlug")
    b.update(
        length_m=length,
        diameter_m=2 * number(nose, "aftradius"),
        nose_length_m=number(nose, "length"),
        nose_shape=nose.findtext("shape"),
        fin_count=int(number(fin, "fincount")),
        fin_root_m=chord,
        fin_tip_m=equivalent_tip,
        fin_sweep_m=sweep,
        fin_span_m=span,
        fin_position_m=x0,
        fin_thickness_m=number(fin, "thickness"),
        fin_profile=fin.findtext("crosssection"),
        surface_roughness_m=ROUGHNESS[fin.findtext("finish")],
        launch_lug_count=1,
        launch_lug_length_m=number(lug, "length"),
        launch_lug_outer_diameter_m=2 * number(lug, "radius"),
        launch_lug_inner_diameter_m=2
        * (number(lug, "radius") - number(lug, "thickness")),
        parts=parts(cache / CONFIG),
        drag_model="geometry",
        drag_scale=1.0,
        powered_base_diameter_m=0.0,
    )
    return dict(
        polygon_area_m2=area,
        equivalent_tip_m=equivalent_tip,
        literal_tip_m=literal_tip,
        literal_trapezoid_area_m2=(literal_tip + chord) * span / 2,
    )


def projects(cache):
    design, eng = cache / DESIGN, cache / MOTOR
    native = import_ork(design, motor_directories=[eng.parent])
    rejected = Counter(
        r["item"] for r in native["report"]["items"] if r["status"] == "rejected"
    )
    require(
        native["project"] is None and rejected["freeformfinset"],
        "Reassess native import mapping",
    )
    doc, _ = read_document(design)
    project = default_project()
    project.update(
        name="Green Eggs • C11-5", notes="Retrospective check only", rigid_body={}
    )
    fins = mapped_body(project["body"], doc, cache)
    (eng_data,) = read_eng(eng)
    mount = doc.find(".//motormount")
    engine = mount.find("motor")
    delay = number(engine, "delay")
    require(
        eng_data["name"] == engine.findtext("designation") == "C11"
        and eng_data["manufacturer"] == engine.findtext("manufacturer") == "Estes"
        and delay in eng_data["ejection_delays_s"],
        "Commercial motor mismatch",
    )
    pos = (
        project["body"]["length_m"]
        + number(mount, "overhang")
        - eng_data["length_m"] / 2
    )
    eng_data["curve"].insert(0, [0.0, 0.0])
    eng_data.update(ejection_delay_s=delay, position_m=pos, propellant_position_m=pos)
    project["motor"].update(eng_data)
    conditions = doc.find(".//simulation/conditions")
    require(
        conditions.find("atmosphere").get("model") == "isa"
        and number(conditions, "windturbulence") == 0.0,
        "Unrecognized launch conditions",
    )
    project["launch"].update(
        altitude_m=532.0,
        rail_length_m=number(conditions, "launchrodlength"),
        rail_tilt_deg=number(conditions, "launchrodangle"),
        rail_azimuth_deg=number(conditions, "launchroddirection"),
    )
    project["wind"].update(mode="constant", speed_m_s=number(conditions, "windaverage"))
    project["recovery"].update(
        mode="motor_delay",
        delay_s=0.0,
        drag_coefficient=0.8,
        area_m2=math.pi * (number(doc.find(".//parachute"), "diameter") / 2) ** 2,
    )
    project["solver"].update(method="LSODA", rtol=1e-9, atol=1e-11, output_step_s=0.005)
    validate_project(project)
    literal = deepcopy(project)
    literal["body"]["fin_tip_m"] = fins["literal_tip_m"]
    ork = deepcopy(project)
    ork["launch"]["altitude_m"] = number(conditions, "launchaltitude")
    config = dict(primary=project, literal_fin=literal, ork_elevation=ork)
    return config, dict(native_import=False, rejections=rejected, fins=fins)


def run(p, measured):
    motor = build_motor(p)
    start = MassModel(p, motor).at(0.0)
    require(
        math.isclose(start.mass_kg, 0.166041168, abs_tol=1e-12),
        "Duplicated motor or missing dry mass",
    )
    flight = simulate(p, motor)
    summary = flight["summary"]
    height = (
        summary.get("apogee_m") if summary.get("apogee_time_s") is not None else None
    )
    signed = None if height is None else height - measured
    pct = None if signed is None else 100 * abs(signed) / measured
    print(f"{flight['calc_path']} {flight['status']} {height} m")
    return dict(
        launch_altitude_m=p["launch"]["altitude_m"],
        fin_tip_m=p["body"]["fin_tip_m"],
        loaded_mass_kg=start.mass_kg,
        loaded_cg_m=start.cg_m,
        solver=flight["solver_id"],
        status=flight["status"],
        peak_m=height,
        simulation_clock_s=summary.get("apogee_time_s"),
        difference_m=signed,
        absolute_pct=pct,
        within_10_pct=None if pct is None else pct <= 10,
        model_flags=flight["assessment"]["model_flags"],
        warnings=flight["warnings"],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--fetch",
        action="store_true",
        help="Retrieve missing files from the pinned commit",
    )
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Use a new destination")
    rev = verify_sources(args.cache, args.fetch)
    configs, mapping = projects(args.cache)
    obs = evaluate(args.cache / "data")
    runs = {k: run(p, obs["primary"]["peak_m"]) for k, p in configs.items()}
    result = dict(
        version=__version__,
        source_commit=rev,
        independent_flights=1,
        retrospective=True,
        mapping=mapping,
        observed=obs,
        runs=runs,
    )
    with args.output.open("x", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False, allow_nan=False)
        f.write("\n")


if __name__ == "__main__":
    main()
