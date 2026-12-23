"""Verify the 3.1.0 release against completed GitHub schedules and their reports."""

import argparse
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess

from tools.ci import nightly_grid as grid


def download(folder):
    folder.mkdir(parents=True, exist_ok=False)
    # Include one extra run to detect a duplicate on the first counted date.
    endpoint = (
        "repos/{owner}/{repo}/actions/workflows/nightly-grid.yml/runs"
        f"?branch=main&event=schedule&per_page={grid.NIGHTS + 1}"
    )
    data = subprocess.check_output(["gh", "api", endpoint])
    runs = json.loads(data)["workflow_runs"]
    (folder / "runs.json").write_text(json.dumps(runs), encoding="utf-8")
    for run in runs:
        if run["conclusion"] == "success" and run["run_attempt"] == 1:
            key = str(run["id"])
            subprocess.run(
                [
                    "gh",
                    "run",
                    "download",
                    key,
                    "--name",
                    "nightly-report",
                    "--dir",
                    str(folder / key),
                ],
                check=True,
            )


def verify(folder, today, source):
    runs = sorted(
        grid.read(folder / "runs.json"), key=lambda r: r["run_number"], reverse=True
    )
    reports = []
    for i, run in enumerate(runs):
        if (
            run["head_branch"] != "main"
            or run["event"] != "schedule"
            or run["status"] != "completed"
            or run["conclusion"] != "success"
            or run["run_attempt"] != 1
        ):
            if i < grid.NIGHTS:
                raise ValueError(
                    "Need consecutive successful first-attempt main schedules"
                )
            break
        key = str(run["id"])
        report = grid.read(folder / key / "night.json")
        if (
            report["run"] != key
            or report["commit"] != run["head_sha"]
            or report["event"] != "schedule"
            or report["attempt"] != 1
            or not run["created_at"][:10] <= report["day"] <= run["updated_at"][:10]
        ):
            raise ValueError(f"Night does not match GitHub run {key}")
        reports.append(report)
    if len(reports) < grid.NIGHTS:
        raise ValueError("Fewer than 14 scheduled nights")
    last = reports[0]
    day = date.fromisoformat(last["day"])
    if not today - timedelta(days=1) <= day <= today:
        raise ValueError("Outdated or future evidence")
    result = grid.streak(reports, last["day"], source)
    recorded = grid.read(folder / last["run"] / "streak.json")
    if (
        not result["eligible_for_review"]
        or result["unique_cases"] != 14000
        or any(
            recorded[k] != result[k]
            for k in ("through", "clean_nights", "unique_cases", "eligible_for_review")
        )
    ):
        raise ValueError(f"Ineligible or inconsistent streak: {result}")
    if today < date(2027, 1, 7):
        raise ValueError("3.1.0 release window opens on 2027-01-07 UTC")
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--download", action="store_true")
    args = cli.parse_args()
    if args.download:
        download(args.folder)
    print(
        json.dumps(
            verify(args.folder, datetime.now(timezone.utc).date(), grid.fingerprint()),
            indent=2,
        )
    )
