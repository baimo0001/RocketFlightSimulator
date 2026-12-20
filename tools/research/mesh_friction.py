"""Isolate loss of self-convergence at the skin-friction branch on the original projects."""

import argparse
import json
import math
from pathlib import Path
from unittest.mock import patch

import numpy as np

from rocket import fixed
from rocket.environment import flow_numbers
from rocket.kernel import _Flight
from tools.research.mesh_followup import subdivide
from tools.verify_mesh import CONVERGENCE, convergence


def transition(run, trial):
    """At subsonic speed the common compressibility factor cancels at the crossover."""
    aero = run.dynamics.aero
    rough = 0.032 * aero.roughness_ratio**0.2
    critical = math.exp((1 / math.sqrt(rough) + 5.6) / 1.5)
    values = []
    for t, y in zip(trial.t, trial.y.T, strict=True):
        air = run.models.atmosphere.at(run.launch["altitude_m"] + y[2])
        speed = run.fast(t, y, True)["speed"]
        mach, re = flow_numbers(air, speed, aero.length)
        if mach > 0.8:
            raise ValueError("This control only covers the subsonic friction law")
        values.append(re)
    hits = np.flatnonzero(np.diff(np.array(values) >= critical))
    return [
        dict(
            left_s=float(trial.t[j]),
            right_s=float(trial.t[j + 1]),
            left_re=values[j],
            right_re=values[j + 1],
            critical_re=critical,
        )
        for j in hits
    ]


def experiment(index, offset, *, near_peak=False, friction=True):
    original = _Flight.integrate
    touched = []

    def instrument(
        run, rhs, target, phase, on_rail, functions, names, step, rtol, atol
    ):
        args = (run, rhs, target, phase, on_rail, functions, names, step, rtol, atol)
        trial = original(*args)
        if (
            not run.fixed
            or phase not in ("boost", "coast", "delay")
            or run.dynamics.aero.mode != "geometry"
        ):
            return trial
        hits = transition(run, trial) if friction else []
        if (
            near_peak
            and "apogee" in names
            and len(trial.t_events[names.index("apogee")])
        ):
            hits.append(
                dict(left_s=float(trial.t[-2]), right_s=float(trial.t[-1]), peak=True)
            )
        if not hits:
            return trial
        times = np.array([(h["left_s"] + h["right_s"]) / 2 for h in hits])
        base_mesh = fixed.mesh
        selected = []

        def mesh(*args):
            ts = base_mesh(*args)
            local = times[(times >= ts[0]) & (times < ts[-1])]
            indices = np.searchsorted(ts, local, side="right") - 1 + offset
            if any(indices < 0) or any(indices >= len(ts) - 1):
                raise ValueError("No neighbouring control cell in this block")
            starts = ts[indices]
            selected.extend(starts.tolist())
            return subdivide(ts, starts)

        with patch.object(fixed, "mesh", mesh):
            final = original(*args)
        if len(selected) != len(hits):
            raise ValueError("Missing friction control")
        touched.append(
            dict(
                phase=phase,
                refine=run.env["mesh_refine"],
                hits=hits,
                refined_cell_starts_s=selected,
            )
        )
        return final

    with patch.object(_Flight, "integrate", instrument):
        result = convergence(index)
    return dict(result=result, touched=touched)


def study():
    records = []
    for index in CONVERGENCE:
        raw = convergence(index)
        record = dict(
            index=index,
            raw=raw,
            before=experiment(index, -1),
            crossing=experiment(index, 0),
        )
        records.append(record)
        for k in ("raw", "before", "crossing"):
            result = record[k] if k == "raw" else record[k]["result"]
            print(
                index,
                k,
                {
                    name: result["observed_order"][name]
                    for name in ("position_m", "velocity_m_s", "apogee_s", "landing_s")
                },
                flush=True,
            )
    # Factorial check on the one non-monotone case disclosed before the follow-up.
    low = next(row for row in records if row["index"] == 100)
    low["peak_only"] = experiment(100, 0, near_peak=True, friction=False)
    low["both"] = experiment(100, 0, near_peak=True)
    return records


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_text(json.dumps(study(), allow_nan=False, indent=2) + "\n")
