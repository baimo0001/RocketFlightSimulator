"""Independent processing of the original barometer log and the recorded-only correction."""

import csv
from collections import Counter
from itertools import groupby, pairwise
from math import isfinite
from statistics import median

from ..public.compare import peak as raven_peak


def _times(rows):
    times = [float(row["time"]) for row in rows]
    if not all(map(isfinite, times)) or any(b <= a for a, b in pairwise(times)):
        raise ValueError("Missing or inconsistent sample clock")
    return times


def _peak(times, values):
    if len(times) != len(values) or not all(map(isfinite, values)):
        raise ValueError("Invalid altitude column")
    filtered = [median(values[i - 2 : i + 3]) for i in range(2, len(values) - 2)]
    top = max(filtered)
    k = filtered.index(top) + 2
    if top <= 0 or not (filtered[0] < top and filtered[-1] < top):
        raise ValueError("Need both ascent and descent")
    if max(b - a for a, b in pairwise(times[k - 2 : k + 3])) > 10 * median(
        b - a for a, b in pairwise(times)
    ):
        raise ValueError("Gap through the observed peak")
    return dict(peak_m=top, recorded_clock_s=times[k], row_after_filter=k + 1)


def _barometric(pressure):
    if not isfinite(pressure) or pressure <= 0:
        raise ValueError("Expected positive pressures in Pa")
    return 44330 * (1 - (pressure / 101325) ** (1 / 5.255))


def evaluate(directory):
    with (directory / "green_eggs_real_flight_raw.csv").open(
        encoding="utf-8-sig", newline=""
    ) as f:
        original = list(csv.DictReader(f))
    rows = [entry for entry, _ in groupby(original)]
    t = _times(rows)
    h = [float(r["height"]) for r in rows]
    primary = _peak(t, h)
    offsets = [float(r["altitude"]) - z for r, z in zip(rows, h, strict=True)]
    baseline = median(offsets)
    pressure = [float(r["pressure"]) for r in rows]
    baro = list(map(_barometric, pressure))
    end_data = [v for stamp, v in zip(t, pressure, strict=True) if stamp >= t[-1] - 2]
    ground_end = _barometric(median(end_data))
    with (directory / "green_eggs_real_flight.csv").open(
        encoding="utf-8-sig", newline=""
    ) as f:
        corrected = list(csv.DictReader(f))
    labels = Counter(r["source"] for r in corrected)
    if set(labels) != {"recorded", "synthetic"}:
        raise ValueError("Unexpected correction provenance")
    measured = [row for row in corrected if row["source"] == "recorded"]
    if [float(r["pressure"]) for r in measured] != pressure[: len(measured)]:
        raise ValueError("Corrected pressures do not match the original records")
    corrected_t = _times(measured)
    corrected_h = [float(r["height"]) for r in measured]
    dts = [v - u for u, v in pairwise(t)]
    check = raven_peak(list(zip(t, h, strict=True)))
    if check != (primary["peak_m"], primary["recorded_clock_s"], max(h)):
        raise ValueError("Independent peak calculation failed")
    return dict(
        original_count=len(original),
        adjacent_duplicates=len(original) - len(rows),
        retained_count=len(rows),
        raw_clock_limits_s=[t[0], t[-1]],
        raw_first_height_m=h[0],
        median_interval_s=median(dts),
        maximum_interval_s=max(dts),
        raw_maximum_m=max(h),
        raw_maximum_clock_s=t[h.index(max(h))],
        corrected_maximum_m=max(corrected_h),
        corrected_maximum_clock_s=corrected_t[corrected_h.index(max(corrected_h))],
        primary=primary,
        offset_range_m=[min(offsets), max(offsets)],
        onboard_reference_m=baseline,
        pressure_onboard_zero=_peak(t, [v - baseline for v in baro]),
        end_reference_m=ground_end,
        end_samples=len(end_data),
        pressure_end_zero=_peak(t, [v - ground_end for v in baro]),
        correction_counts=labels,
        correction_seam_duplicates=sum(
            a["time"] == b["time"] for a, b in pairwise(corrected)
        ),
        corrected_recorded_only=_peak(corrected_t, corrected_h),
    )
