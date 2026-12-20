"""Observe accepted event states on the archived deployment-substitution cohort."""

import json
from pathlib import Path
from unittest.mock import patch

from rocket import kernel
from rocket.motor import build_motor
from tools.research.deployment_substitution import cases, ex

EVENTS = {
    "rail_exit": "rail",
    "burnout": "burn",
    "apogee": "apex",
    "recovery_trigger": "trigger",
}


def collect(e):
    """Return [t, z, ve, vn, vz] at event roots or the prescribed burnout boundary."""
    project = e["project"]
    event = kernel._Flight.event
    states = {}

    def observe(flight, name, time, value):
        event(flight, name, time, value)
        if name in EVENTS:
            key = EVENTS[name]
            ex.check(
                key not in states and abs(time - flight.t) < 1e-9,
                f"{e['id']} repeated event or boundary mismatch: {name}",
            )
            states[key] = [float(time), *map(float, value[2:6])]

    with patch.object(kernel._Flight, "event", observe):
        result = kernel.integrate_flight(
            project,
            build_motor(project),
            environment={"skip_risk": True},
            retain_samples=False,
        )
    ex.check(
        result["status"] == "landed" and states.keys() == set(EVENTS.values()),
        f"{e['id']} incomplete trajectory",
    )
    ex.check(
        abs(states["apex"][1] - result["summary"]["apogee_m"]) < 1e-8,
        f"{e['id']} peak mismatch",
    )
    ex.check(
        states["apex"][0] < states["trigger"][0]
        and abs(states["apex"][1] - states["trigger"][1] - 0.01) < 1e-8,
        f"{e['id']} inconsistent 1 cm trigger",
    )
    return states


def run():
    data = {}
    for group, local, _, _, project, _ in cases():
        if any(group):
            continue
        key = local["id"]
        row = collect(dict(id=key, project=project))
        ex.check(
            abs(row["apex"][1] - local["apogee_m"]) < 1e-8,
            f"{key} differs from the earlier run",
        )
        data[key] = row
    ex.check(len(data) == 31, "Wrong non-tumble cohort")
    return data


if __name__ == "__main__":
    path = Path("outputs/ascent31/local.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(run(), indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
