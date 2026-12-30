"""Verify a development source snapshot separately from the v2.0.0 verdict."""

import hashlib
import json

from tools.v2_audit import ARCHIVE, ROOT, check, read, release_file, source_changes

BASELINE = ROOT / "validation/development/kernel_312.json"
EXTRA = (
    "rocket/rigid.py",
    "rocket/_rigid.pyx",
    "rocket/_capped.pxi",
    "rocket/capped.py",
    "rocket/_section.pxi",
    "rocket/terrain.py",
    "rocket/stages.py",
    "rocket/section_model.py",
    "rocket/section_loads.py",
    "rocket/section_flight.py",
    "rocket/scenarios.py",
    "rocket/_providers.pxi",
    "rocket/_loads.pxi",
    "rocket/_drag.pxi",
    "rocket/_friction.pxi",
    "rocket/separation.py",
    "rocket/recovery_metrics.py",
    "rocket/trigger_sensor.py",
    "rocket/accelerometer.py",
    "rocket/burn_duration.py",
    "rocket/preflight.py",
    "rocket/fixed.py",
    "rocket/grid_check.py",
    "rocket/numerics.py",
    "tools/build_native.py",
    "tools/v2_invariants.py",
)


def sha(path):
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def snapshot():
    protocol = read(ARCHIVE, "protocol")
    names = (*protocol["files"], *EXTRA)
    return dict(
        python="3.12",
        protocol=protocol["sha256"],
        changed=source_changes(protocol),
        files={name: sha(ROOT / name) for name in names},
    )


def verify():
    locked = json.loads(BASELINE.read_text())
    check(snapshot() == locked, "Live model differs from the Python 3.12 development baseline")
    return locked


def verify_history(report):
    locked = verify()
    check(report["source_changes"] == locked["changed"], "Unaccounted change to a locked model")
    # v2.0.0 had just one change from the pre-ballistic qualification.
    protocol = read(ARCHIVE, "protocol")
    changed = [name for name, h in protocol["files"].items() if sha(release_file(name)) != h]
    check(changed == ["rocket/kernel.py"], "Archived source drift")
    return dict(report, source_changes=changed)


if __name__ == "__main__":
    print("Verified development sources:", len(verify()["files"]))
