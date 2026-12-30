"""Rebuild the two frozen projects from the public ORK and matching local engine records."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
from urllib.request import urlopen

from validation.development.v41.public import compare as public
from .channels import require

HERE = Path(__file__).resolve().parent
MODEL = "StandardMiniDX3WAvionics"
CLIMATE = {"G77R/L": (34, 0), "G79W/L": (40, 1)}


def verified_files(cache, rows, fetch):
    files = []
    for row in rows:
        name = row.get("file", row["url"].rsplit("/", 1)[-1])
        require(name == Path(name).name, "Expected a local filename")
        path = cache / name
        download = fetch and not path.exists()
        if download:
            with urlopen(row["url"], timeout=120) as src:
                data = src.read(row["size"] + 1)
        else:
            data = path.read_bytes()
        require(
            len(data) == row["size"] and sha256(data).hexdigest() == row["sha256"],
            f"Changed input: {path.name}",
        )
        if download:
            with path.open("xb") as out:
                out.write(data)
        files.append(path)
    return files


def inputs(cache, jar, fetch=False):
    for row in (HERE / "frozen.sha256").read_text().splitlines():
        digest, name = row.split("  ")
        require(
            sha256((HERE / name).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            == digest,
            f"Modified preregistration: {name}",
        )
    spec = json.loads((HERE / "sources.json").read_bytes())
    for name, digest in spec["helpers"].items():
        require(
            sha256(
                (public.HERE / name).read_bytes().replace(b"\r\n", b"\n")
            ).hexdigest()
            == digest,
            f"Unexpected helper: {name}",
        )
    require(
        sha256(jar.read_bytes()).hexdigest() == spec["jar_sha256"],
        "Wrong OpenRocket release",
    )
    files = verified_files(cache, spec["files"], fetch)
    weather = files[3].read_text(encoding="utf-8")
    for model, (temp, wind) in CLIMATE.items():
        (row,) = [
            line
            for line in weather.splitlines()
            if line.startswith("05-Feb-21") and model[:3] in line
        ]
        fields = row.split("|")
        require(int(fields[5]) == temp and int(fields[7]) == wind, "Changed weather")
    frame = public.read_document(files[4])[0]
    mapping = {
        n.findtext("designation"): n
        for n in frame.findall(".//motor")
        if n.findtext("manufacturer") == "AeroTech"
    }
    for model, digest in spec["motors"].items():
        require(
            mapping[model].findtext("digest") == digest
            and float(mapping[model].findtext("delay")) == 10.0,
            "Unexpected motor",
        )
    # F67 is used only to reconstruct the original airframe and fixed aft face.
    # Its mass, delay and thrust are replaced before any simulation takes place.
    digests = sorted([*spec["motors"].values(), mapping["F67W"].findtext("digest")])
    lines = subprocess.check_output(
        [
            "java",
            "-Djava.awt.headless=true",
            "-cp",
            jar,
            public.HERE / "MotorInputs.java",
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
    require(sorted(motors) == digests, "Missing database records")
    cases = []
    for model, digest in spec["motors"].items():
        p, _ = public.project("20191115_original", {MODEL: frame}, motors)
        m = p["motor"]
        record = motors[digest]
        position = m["position_m"] + (m["length_m"] - record["length_m"]) / 2
        m.update(
            **record,
            position_m=position,
            propellant_position_m=position,
            ejection_delay_s=10.0,
        )
        p["body"]["powered_base_diameter_m"] = 0.0
        p["name"] = "MiniDX3 " + model.replace("/", "-")
        temp, wind = CLIMATE[model]
        p["launch"].update(temperature_k=(temp - 32) * 5 / 9 + 273.15)
        p["wind"].update(speed_m_s=wind * 0.44704)
        require(
            record["diameter_m"] == 0.029
            and p["recovery"]["mode"] == "motor_delay"
            and p["launch"]["sea_level_pressure_pa"] == 101325
            and p["solver"]["output_step_s"] == 0.005
            and p["body"]["drag_scale"] == 1,
            "Unregistered configuration",
        )
        (source,) = [x for x in files[:2] if model[:3] in x.name]
        cases.append((source, p))
    return cases
