"""Exercise the IMU importer on the fixed Nene example without retaining location channels."""

import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

import numpy as np

from rocket import flight_log
from rocket.project import ProjectError

SHA256 = "a1b33b9a603a440593d1cc2e19c4a2634c8f24fc824c58b4f2cb983a6e900486"
MISSING = 135  # Zero-based offset in data, after the two header rows.
G = 9.80665


def standardize(path, rows):
    with path.open("x", newline="", encoding="utf-8") as stream:
        out = csv.writer(stream)
        out.writerow(flight_log.REQUIRED)
        for t, ax, ay, az, gx, gy, gz, h in rows:
            out.writerow((t / 1000, h, math.radians(gy), math.radians(gz), math.radians(gx), ay, az, ax))


def extract(raw):
    if hashlib.sha256(raw).hexdigest() != SHA256:
        raise ValueError("Unexpected source bytes")
    stream = csv.reader(io.StringIO(raw.decode("utf-8-sig")))
    next(stream)
    fields = [name.strip() for name in next(stream)]
    wanted = ["time (ms)", *(f"acc_{k} (m/s^2)" for k in "xyz"),
              *(f"gyro_{k} (dps)" for k in "xyz"), "baro_alt (m)"]
    indices = [fields.index(key) for key in wanted]
    rows = [[float(row[i]) for i in indices] for row in stream]
    if len(rows) != 4698 or not all(math.isfinite(x) for row in rows for x in row):
        raise ValueError("Missing or non-finite records")
    near = [row[0] for row in rows[MISSING-1:MISSING+2]]
    if near != [-31, 1071727, 14]:
        raise ValueError("Clock diagnostic no longer applies")
    return rows, near


def check_data(rows, data):
    # Independent scalar calculations in source units. No simulated trajectory enters here.
    start = next(i for i in range(len(rows)-2) if all(r[1] > 2*G for r in rows[i:i+3]))
    base = [median(r[i] for r in rows[:start]) for i in (1, 2, 3)]
    if not (0.8 < base[0]/G < 1.2 and math.hypot(*base[1:])/G < 0.25):
        raise ValueError("Pre-launch direction inconsistent with the stated mapping")
    t0 = rows[start][0]
    zero = median(r[-1] for r in rows[:start])
    tops = [median(r[-1] for r in rows[i:i+5]) for i in range(start, len(rows)-4)]
    height = max(tops)-zero
    center = start+2+tops.index(max(tops))
    peak_time = (rows[center][0]-t0)/1000
    dt = [b[0]-a[0] for a, b in zip(rows[:-1], rows[1:], strict=True)]
    t = data["time_s"]
    rate, norm, force = flight_log._channels(data)
    actual = flight_log.trigger_index(t, force, "Nene")
    warnings = []
    top = flight_log._peak(t-t[actual], data["altitude_m"], actual, warnings)
    if actual != start or warnings:
        raise ValueError("Trigger or maximum not recovered")
    np.testing.assert_allclose(top, [height, peak_time], atol=1e-10, rtol=0)
    channels = [t, data["altitude_m"], *[data[k] for k in flight_log.RATES + flight_log.FORCES]]
    expected = [(ms*0.001, h, gy*math.pi/180, gz*math.pi/180, gx*math.pi/180, ay, az, ax)
                for ms, ax, ay, az, gx, gy, gz, h in rows]
    np.testing.assert_allclose(np.column_stack(channels), expected, atol=1e-10, rtol=0)
    cross = [(r[4]*math.pi/180, math.hypot(*r[4:7])*math.pi/180, r[1]) for r in rows]
    np.testing.assert_allclose(np.column_stack((rate, norm, force)), cross, atol=1e-10, rtol=0)
    return dict(
        diagnostic_frames=len(rows), start_data_row=start+1, trigger_s=t0/1000,
        pad_accel_xyz_source_m_s2=base, median_dt_ms=median(dt), max_dt_ms=max(dt),
        pad_baro_m=zero, filtered_peak_m=height, peak_time_after_trigger_s=peak_time,
        unfiltered_max_baro_m=max(r[-1] for r in rows),
        ascent_max_abs_roll_rad_s=float(np.max(np.abs(rate[start:center]))),
        ascent_max_angular_speed_rad_s=float(np.max(norm[start:center])),
        ascent_max_axial_m_s2=float(np.max(force[start:center])),
    )


def verify(source):
    rows, near = extract(source.read_bytes())
    with TemporaryDirectory() as directory:
        bad = Path(directory)/"raw-clock.csv"
        standardize(bad, rows)
        try:
            flight_log.read_flight_log(bad)
        except ProjectError as exc:
            if "严格递增" not in str(exc):
                raise
        else:
            raise ValueError("The original clock reversal was silently accepted")
        kept = rows[:MISSING] + rows[MISSING+1:]
        sample = Path(directory)/"diagnostic.csv"
        standardize(sample, kept)
        diagnostic = check_data(kept, flight_log.read_flight_log(sample)["data"])
    return dict(sha256=SHA256, original_frames=len(rows), accepted_original=False,
                rejected_data_row=MISSING+1, clock_ms=near, diagnostic=diagnostic,
                use="Import diagnostics only. No prediction, fit or flight qualification.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.source), allow_nan=False, indent=2))
