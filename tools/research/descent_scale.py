"""Separate clock and reference differences from one archived deployment state."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from unittest.mock import patch
import numpy as np

from tools.research import gust_external as ex
from tools.research.review21 import DATA, read, save, start


def matched(case):
    entry, record, refs = case
    p = entry["project"]
    step = p["wind"]["gust_step_s"]
    out = dict(id=entry["id"], or_land=entry["events"]["GROUND_HIT"])

    def compare(rhs, t, end, y, names, cancel):
        old = ex.recovery23.descent(rhs, t, end, y, names, cancel)
        new = ex.recovery23.descent(
            rhs,
            t,
            end,
            y,
            names,
            cancel,
            gust_step_s=step,
            max_step_s=p["solver"]["max_step_s"],
        )
        if not old.t_events[0] or not new.t_events[0]:
            raise ValueError("Missing descent event")
        out.update(
            start_s=t,
            old=float(old.t[-1]),
            new=float(new.t[-1]),
            tight=ex.adaptive_descent(rhs, t, end, y, step, 1e-12)[2],
        )
        return new

    with patch.object(ex.replay, "descent", compare):
        r = ex.replay.matched_descent(entry, record, refs["frozen"]["state"])
    out["early"] = bool(r["early"])
    return out


def run(output, workers):
    meta = start()
    _, original, entries, snapshot = ex.inputs()
    raw, _ = ex.load(ex.DATA)
    with ProcessPoolExecutor(workers) as pool:
        rows = list(
            pool.map(matched, ex.pairs(entries, original, snapshot, raw["external"]))
        )
    save(output, meta, rows)


def analyze(rows):
    raw, report = ex.load(ex.DATA)
    for r, s in zip(rows, raw["local"], strict=True):
        if (
            r["id"] != s["id"]
            or abs(r["new"] - r["or_land"] - s["matched_delta_s"]["frozen"]) > 1e-9
        ):
            raise ValueError("Different matched entry")

    def delta(a, b):
        return np.asarray([r[a] - r[b] for r in rows])

    def p95(a, b):
        return float(np.percentile(abs(delta(a, b)), 95))

    scale = report["same_entry_vs_dop853_tight"]["old"]["p95_s"]
    replay = p95("new", "or_land")
    return dict(
        count=len(rows),
        old_local_scale_s=scale,
        replay_s=replay,
        ratio=replay / scale,
        matched_p95_s={
            a + "_vs_" + b: p95(a, b)
            for a, b in (
                ("new", "tight"),
                ("old", "tight"),
                ("or_land", "tight"),
                ("old", "or_land"),
            )
        },
        matched_ratio=replay / p95("old", "tight"),
        corr_old_or=float(
            np.corrcoef(delta("old", "tight"), delta("or_land", "tight"))[0, 1]
        ),
        new_closer=int(sum(abs(delta("new", "tight")) < abs(delta("old", "tight")))),
        improved_time_local=sum(
            abs(r["t_land"] - r["dop853_tight"][2])
            < abs(r["old_t_land"] - r["dop853_tight"][2])
            for r in raw["local"]
        ),
        failed=not ex.matched_passes(replay, report["matched_p95_limit_s"]),
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, default=DATA / "descent.json.gz")
    cli.add_argument("--workers", type=int, default=2)
    cli.add_argument("--run", action="store_true")
    args = cli.parse_args()
    if args.run:
        run(args.output, args.workers)
    print(analyze(read(args.output)))
