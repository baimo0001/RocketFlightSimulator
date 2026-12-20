"""Exercise the unmodified v2.0.0 project reader, validator and writer offline."""

import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import zipfile

from rocket.dispersion import validate_config
from rocket.numerics import with_preset
from rocket.project import default_project, load_project, save_project
from tools.research.review21 import start

RELEASE = "eaec77d7a74f862d1b7cb4add6437ef8a249aa40"
READER = """
from pathlib import Path
from rocket import __version__
from rocket.project import load_project,save_project,ProjectError
from rocket.dispersion import project_config
assert __version__ == "2.0.0"
for name in ["fixed","panel","fast","reference","custom"]:
    p=load_project(name+".json")
    assert p["solver"]["method"] == ("Radau" if name=="custom" else "LSODA")
    if name in ("fixed","panel"):
        assert p["solver"]["rtol"] == 1e-5 and p["attitude"]["max_step_s"] == .02
    if name=="panel":
        assert project_config(p)["trials"] == 128
    save_project(p,name+"-resaved.json")
    print("2.0.0",name,p["solver"]["method"],p["solver"]["rtol"])
for name in ["direct","direct-panel"]:
    try:
        load_project(name+".json")
    except ProjectError as exc:
        print(name,"rejected as expected",exc)
    else:
        raise ValueError("Negative control accepted")
"""


def verify():
    start()
    print("v2.0.0", RELEASE, flush=True)
    source = subprocess.check_output(
        ["git", "archive", "--format=zip", RELEASE, "rocket"]
    )
    with TemporaryDirectory() as folder:
        root = Path(folder)
        with zipfile.ZipFile(io.BytesIO(source)) as z:
            z.extractall(root)
        projects = {
            k: with_preset(default_project(), k) for k in ("fixed", "fast", "reference")
        }
        projects["panel"] = dict(
            projects["fixed"],
            montecarlo=validate_config(
                dict(
                    numerical_preset="fixed",
                    trials=128,
                    sampling="sobol",
                    profile_sigma_m_s=0.1,
                )
            ),
        )
        projects["custom"] = default_project()
        projects["custom"]["solver"].update(method="Radau", rtol=2e-6)
        for name, p in projects.items():
            save_project(p, root / (name + ".json"))
        (root / "direct.json").write_text(json.dumps(projects["fixed"]))
        (root / "direct-panel.json").write_text(
            json.dumps(
                dict(projects["fast"], montecarlo=projects["panel"]["montecarlo"])
            )
        )
        subprocess.run([sys.executable, "-E", "-c", READER], cwd=root, check=True)
        for name, p in projects.items():
            if load_project(root / (name + "-resaved.json")) != p:
                raise ValueError(("Round trip changed", name))
        print("5/5 round-trips matched")


if __name__ == "__main__":
    verify()
