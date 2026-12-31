"""Stage the offline user manuals. Research archives and screenshots stay online."""

from pathlib import Path
from importlib.metadata import distribution
import os
import posixpath
import re
import shutil
from urllib.parse import quote

from rocket import __version__

ROOT = Path(__file__).resolve().parents[2]
STAGE = ROOT / "build/user-manual"
TUTORIAL_PLOTS = {
    "docs/images/tutorial-flight.png",
    "docs/images/tutorial-replay.png",
    "docs/images/tutorial-calibration.png",
    "docs/images/tutorial-dispersion.png",
}
MANUALS = {
    "README.md",
    "CHANGELOG.md",
    "docs/README.md",
    "docs/INSTALL.md",
    "docs/CLI.md",
    "docs/MODELS.md",
    "docs/RESEARCH.md",
    "docs/releases/README.md",
    "docs/V3_RELEASE_CRITERIA.md",
    "docs/V31_RELEASE_CRITERIA.md",
    "docs/V31_VALIDATION.md",
    "docs/NDRT_RECOVERY.md",
    "docs/NDRT_OPENING.md",
    "docs/NDRT_RESPONSE.md",
    "docs/USAGE.md",
    "docs/SEPARATION.md",
    "docs/AERODYNAMICS.md",
    "docs/CALIBRATION.md",
    "docs/CONFIGURATIONS.md",
    "docs/FLIGHT_CARD.md",
    "docs/FLIGHT_LOG.md",
    "docs/THRUST_BATCH.md",
    "docs/releases/v4.2.0.md",
    "docs/MONTE_CARLO.md",
    "docs/ORK_IMPORT.md",
    "docs/THREE_DIMENSIONAL_FLIGHT.md",
    "docs/UI.md",
    "docs/V41_CHARTS.md",
    "docs/V2_DISTRIBUTION.md",
    "docs/V2_MODELS.md",
    "docs/VALIDITY.md",
    "docs/releases/v2.0.0.md",
    "docs/releases/v3.0.0.md",
    "docs/releases/v3.1.0.dev1.md",
    "docs/releases/v3.1.0rc1.md",
    "docs/releases/v3.1.0.md",
    "docs/releases/v3.2.0.md",
    "docs/releases/v4.0.0.md",
    "docs/releases/v4.1.0.dev1.md",
    "docs/releases/v4.1.0.md",
    "docs/V3_REVIEW.md",
    # V3_PROTOCOL.md is the byte-exact registration used by the archived study.
    "docs/V3_PROTOCOL_GUIDE.md",
    "docs/FLIGHT_PREREGISTRATION.md",
}
REF = os.getenv("GITHUB_SHA") or ("main" if ".dev" in __version__ else "v" + __version__)
ONLINE = f"https://github.com/baimo0001/RocketFlightSimulator/blob/{REF}/"


def rendered(name):
    def resolve(match):
        label, target = match.groups()
        path, marker, anchor = target.partition("#")
        relative = posixpath.normpath(posixpath.join(posixpath.dirname(name), path))
        if (
            not path
            or ":" in path
            or relative in MANUALS
            or relative in TUTORIAL_PLOTS
            or relative == "examples"
            or relative.startswith("examples/")
            or relative.startswith("docs/licenses/")
            or relative
            in (
                "LICENSE",
                "THIRD_PARTY_NOTICES.md",
                "rocket/assets/flight-card.schema.json",
            )
        ):
            return match[0]
        # Plain links keep offline readers from fetching screenshots in the background.
        online = ONLINE.replace("/blob/", "/tree/") if (ROOT / relative).is_dir() else ONLINE
        return f"[{label}]({online}{quote(relative)}{marker}{anchor})"

    raw = (ROOT / name).read_text(encoding="utf-8-sig")
    return re.sub(r"!?\[([^\]]+)\]\(([^)]+)\)", resolve, raw)


def stage():
    if STAGE.exists():
        shutil.rmtree(STAGE)
    for name in sorted(MANUALS):
        path = STAGE / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rendered(name), encoding="utf-8")
    for name in sorted(TUTORIAL_PLOTS):
        path = STAGE / name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, path)
    notices = ROOT / "docs/licenses"
    if notices.exists():
        shutil.copytree(notices, STAGE / "docs/licenses")
    for package in ("jsonschema", "jsonschema-specifications", "referencing", "rpds-py", "attrs"):
        dist = distribution(package)
        files = [f for f in dist.files if f.name in ("LICENSE", "COPYING", "LICENSE.txt")]
        if not files:
            raise FileNotFoundError(f"Missing notice for {package}")
        for i, file in enumerate(files):
            shutil.copyfile(dist.locate_file(file), STAGE / f"docs/licenses/{package}-{i}.txt")


if __name__ == "__main__":
    stage()
