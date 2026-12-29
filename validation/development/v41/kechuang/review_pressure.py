"""Offline consistency check for the public pressure channel in Kechuang post 489874.

No timestamps, acceleration scale or attitude convention are inferred.
"""

import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path
from statistics import median

LOG_HASH = "fc38fd101cd58b318ca6ab46a1f9998c3cba2b0927d77b1fff306b7ec3ae1eca"
SOURCE = "https://www.kechuang.org/p/489874"


def review(source: Path):
    raw = source.read_bytes()
    if hashlib.sha256(raw).hexdigest() != LOG_HASH:
        raise ValueError("文件与原帖 18 楼 LOG.txt 不一致，不能使用本次分段判据")
    samples = [
        tuple(map(int, row)) for row in csv.reader(io.StringIO(raw.decode("ascii")))
    ]
    if len(samples) != 1015 or any(len(row) != 3 for row in samples):
        raise ValueError("原始记录应为 1015 行三列整数")

    # The first run of clipped negative readings is used only as a sample
    # boundary, neither an acceleration threshold nor a time estimate.
    pressure, _, third = zip(*samples, strict=True)
    boundary = third.index(-32768)
    if boundary < 5 or third[boundary : boundary + 3] != (-32768,) * 3:
        raise ValueError("未找到预期的连续触底读数")
    pad = median(pressure[:boundary])
    filtered = [
        median(pressure[i - 2 : i + 3]) for i in range(boundary + 2, len(samples) - 2)
    ]
    minimum = min(filtered)
    peak_index = boundary + 2 + filtered.index(minimum)
    if not (0 < minimum < pad and pressure[-1] > minimum):
        raise ValueError("气压序列没有覆盖峰顶")

    # Invert the same lapse-rate law as rocket.atmosphere.atmosphere, but
    # with measured relative pressure and an assumed local temperature.
    def altitude(reference, peak, temperature):
        return (
            temperature
            / 0.0065
            * (-math.expm1(0.0065 * 287.05287 / 9.80665 * math.log(peak / reference)))
        )

    return {
        "source": SOURCE,
        "sha256": LOG_HASH,
        "samples": len(samples),
        "pre_boundary_samples": boundary,
        "third_column_minimum_count": third.count(-32768),
        "pre_boundary_pressure_median_raw": pad,
        "lowest_pressure_raw": min(pressure),
        "lowest_pressure_median5_raw": minimum,
        "first_peak_sample_one_based": peak_index + 1,
        "apparent_height_m": {
            f"{c}C": round(altitude(pad, minimum, 273.15 + c), 3) for c in (0, 15, 30)
        },
        "sensitivity_15C_m": {
            "last_50_pre_boundary_samples": round(
                altitude(median(pressure[boundary - 50 : boundary]), minimum, 288.15), 3
            ),
            "first_50_samples": round(
                altitude(median(pressure[:50]), minimum, 288.15), 3
            ),
            "no_median_filter": round(altitude(pad, min(pressure), 288.15), 3),
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path, help="原帖 18 楼公开的 LOG.txt")
    print(
        json.dumps(
            review(parser.parse_args().log),
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        )
    )
