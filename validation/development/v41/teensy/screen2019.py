"""Check the older F67 logs for usable channels, without assigning a body frame."""

import argparse
import json
from pathlib import Path

import numpy as np

from .channels import G, require, trigger
from .inputs import HERE, verified_files


def inspect(path):
    raw = {name: [] for name in ("A", "G", "HG", "Alt")}
    with path.open(encoding="ascii") as source:
        for line in source:
            fields = line.split("\t")
            name = fields[0]
            if name not in raw:
                continue
            if name == "Alt":
                require(fields[2::2] == ["P", "MSL"], "Unknown altitude format")
                values = fields[1::2]
            else:
                values = fields[1:]
            raw[name].append(list(map(float, values)))
    sensors = {k: np.asarray(items).T for k, items in raw.items()}
    clock = {}
    for name, values in sensors.items():
        dt = np.diff(values[0])
        require(
            np.isfinite(values).all() and min(dt) > 0, "Corrupt data or time reversal"
        )
        clock[name] = dict(
            samples=len(values[0]),
            median_dt_us=float(np.median(dt)),
            max_dt_us=float(max(dt)),
            gaps_over_10_medians=int(sum(dt > 10 * np.median(dt))),
        )
    a = sensors["A"]
    g = sensors["G"]
    alt_t, pressure, msl = sensors["Alt"]
    require(min(pressure) > 0, "Nonpositive pressure")
    row = dict(
        file=path.name,
        clock=clock,
        body_axes_confirmed=False,
        max_abs_component_m_s2=float(np.max(abs(a[1:]))),
        max_abs_component_deg_s=float(np.max(abs(g[1:]))),
    )
    # An unregistered diagnostic marker only. Never substitute this norm for axial launch.
    i = trigger(np.linalg.norm(a[1:], axis=0) / G)
    if i is None:
        return {**row, "height_issue": "No candidate marker"}
    t0 = a[0, i]
    pre = (alt_t >= t0 - 1e6) & (alt_t < t0)
    post = (alt_t >= t0) & (alt_t <= t0 + 30e6)
    row.update(norm_candidate_s=t0 / 1e6)
    if (
        alt_t[0] > t0 - 1e6
        or alt_t[-1] < t0 + 30e6
        or clock["Alt"]["gaps_over_10_medians"]
        or clock["A"]["gaps_over_10_medians"]
    ):
        return {**row, "height_issue": "Insufficient continuous record"}
    smooth = np.median(np.lib.stride_tricks.sliding_window_view(msl, 5), axis=1)
    j = int(np.argmax(smooth)) + 2
    if not (post[j] and j > 2 and j < len(msl) - 3 and msl[post][-1] < smooth[j - 2]):
        return {
            **row,
            "height_issue": "Global peak outside candidate ascent or no descent",
        }
    row.update(
        diagnostic_relative_peak_m=float(smooth[j - 2] - np.median(msl[pre])),
        seconds_from_norm_candidate=float((alt_t[j] - t0) / 1e6),
    )
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--fetch", action="store_true")
    args = parser.parse_args()
    if args.out.exists():
        parser.error("Use a new output file")
    args.cache.mkdir(exist_ok=True, parents=True)
    paths = verified_files(
        args.cache, json.loads((HERE / "sources2019.json").read_bytes()), args.fetch
    )
    rows = [inspect(path) for path in paths if path.suffix == ".TXT"]
    require(len({r["file"] for r in rows}) == 7, "Expected seven distinct sources")
    with args.out.open("x", encoding="utf-8") as output:
        json.dump({"records": rows}, output, indent=2, allow_nan=False)
        output.write("\n")


if __name__ == "__main__":
    main()
