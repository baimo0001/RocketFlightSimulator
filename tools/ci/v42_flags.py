"""Run this same driver from either checkout. v4.1 snapshots lack warning fields."""

from concurrent.futures import ProcessPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path.cwd()))
from tools import v4_qualification as q  # noqa: E402
from tools.verify_diagnostics import FLAGS, DECISIONS  # noqa: E402


def flags(index):
    p = q.project(index)
    f = q.run_project(p, compare_models=False)["flight"]
    a = f["assessment"]
    return dict(
        index=index,
        input_sha256=q.digest(p),
        status=f["status"],
        assessment={k: a[k] for k in (*FLAGS, *DECISIONS)},
        warnings=f["warnings"],
        stable=f["statically_stable"],
        subsonic=f["valid_subsonic"],
    )


def capture(target, workers):
    if q.ROOT.resolve() != Path.cwd().resolve():
        raise ValueError("Wrong source tree")
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    with ProcessPoolExecutor(workers) as pool:
        rows = list(pool.map(flags, range(q.COUNT)))
    with target.open("x", encoding="utf8") as out:
        json.dump(
            dict(
                commit=commit,
                run=os.getenv("GITHUB_RUN_ID"),
                attempt=os.getenv("GITHUB_RUN_ATTEMPT"),
                environment=q.environment(),
                rows=rows,
                sha256=q.digest(rows),
            ),
            out,
            allow_nan=False,
        )


if __name__ == "__main__":
    capture(Path(sys.argv[1]), int(sys.argv[2]))
