"""Release admission, frozen claim scope and run identity. Standard library only."""

import hashlib
import json
import os
from pathlib import Path
import subprocess

from rocket import __version__

ROOT = Path(__file__).resolve().parents[2]
FILE = "validation/release/v42/gates.json"
FREEZE = "9d5fc61354e53867b8d5a47e6de6dd4178e213b0"
SHA = "76116374a2f37abcba57a021b7912a1f3b85114741ffcb12e6cef4b207968006"


def gates():
    raw = (ROOT / FILE).read_bytes()
    if hashlib.sha256(raw).hexdigest() != SHA:
        raise ValueError(
            "Frozen release gates changed. Register a new round and reason."
        )
    rules = json.loads(raw)
    if rules["version"] != __version__ or rules["rc1"] or not rules["reason"].strip():
        raise ValueError("Unexpected version or missing freeze reason")
    return rules


def admission(current, prior, jobs, reason):
    if current["run_attempt"] != 1:
        raise ValueError("Re-running jobs is forbidden")
    cancelled = []
    for run in prior:
        if run["id"] == current["id"] or run["run_number"] >= current["run_number"]:
            continue
        if run["head_sha"] != current["head_sha"]:
            continue
        if run["conclusion"] != "cancelled" or run["run_attempt"] != 1:
            raise ValueError(
                "Previous qualification on this commit requires a code change"
            )
        if any(
            j.get("runner_id")
            or j.get("runner_name")
            or any(
                s.get("started_at")
                or s["conclusion"] not in ("skipped", "cancelled", None)
                for s in j.get("steps", [])
            )
            for j in jobs(run["id"])
        ):
            raise ValueError("A runner or step already started")
        cancelled.append(run["id"])
    if cancelled and not reason.strip():
        raise ValueError("A cancellation reason is required")
    return cancelled


def remote_history(current, repo, reason):
    def pages(path, key):
        raw = subprocess.check_output(
            ["gh", "api", "--paginate", "--slurp", f"repos/{repo}/actions/{path}"]
        )
        return [item for page in json.loads(raw) for item in page[key]]

    runs = pages(
        "workflows/release.yml/runs?per_page=100&head_sha=" + current["head_sha"],
        "workflow_runs",
    )
    if not any(r["id"] == current["id"] for r in runs):
        raise ValueError("Missing current run in history")
    return admission(
        current,
        runs,
        lambda run: pages(f"runs/{run}/jobs?filter=all&per_page=100", "jobs"),
        reason,
    )


def claims(notes, archive):
    rules = gates()
    c1 = rules["C1"]
    if archive["gates_sha256"] != SHA or len(archive["cases"]) != len(c1["cases"]):
        raise ValueError("Wrong C1 freeze or incomplete observations")
    passed = True
    for i, (record, inputs) in enumerate(
        zip(archive["cases"], c1["cases"], strict=True)
    ):
        if record["inputs"] != inputs or record["index"] != i:
            raise ValueError("Changed or reordered C1 case")
        d = record["differences"]
        valid = all(
            d[k] is not None and abs(d[k]) <= limit for k, limit in c1["limits"].items()
        )
        passed &= valid
    if passed != archive["passed"]:
        raise ValueError("C1 status disagrees with measurements")
    statuses = {"C1": "通过" if passed else "未通过", "C2": "未满足", "C3": "未满足"}
    for k in rules["H7"]["claims"]:
        rows = [s for s in notes.splitlines() if s.startswith("## " + k + " ")]
        if rows != [f"## {k} {statuses[k]}"]:
            raise ValueError("Missing or misleading conclusion " + k)
    if "已验证" in notes or not all(
        s in notes for s in ("实验", "Mach", "未签名", "未公证", "事后", "G69")
    ):
        raise ValueError("Missing limitations or unsupported verification claim")
    return statuses


def preflight():
    rules = gates()
    if (
        subprocess.check_output(["git", "show", f"{FREEZE}:{FILE}"])
        != (ROOT / FILE).read_bytes()
    ):
        raise ValueError("Frozen policy does not match history")
    subprocess.run(["git", "merge-base", "--is-ancestor", FREEZE, "HEAD^"], check=True)
    if (
        subprocess.check_output(["git", "rev-parse", "v4.1.0^{}"], text=True).strip()
        != rules["baseline"]
    ):
        raise ValueError("Wrong baseline tag")
    result = dict(round=rules["round"], gates_sha256=SHA, reason=rules["reason"])
    if os.getenv("GITHUB_ACTIONS") == "true":
        current = {
            field: int(os.environ["GITHUB_" + var])
            for field, var in [
                ("id", "RUN_ID"),
                ("run_number", "RUN_NUMBER"),
                ("run_attempt", "RUN_ATTEMPT"),
            ]
        }
        current["head_sha"] = os.environ["GITHUB_SHA"]
        reason = os.getenv("RETRY_REASON", "")
        result.update(
            current,
            retry_reason=reason,
            prior_cancelled=remote_history(
                current, os.environ["GITHUB_REPOSITORY"], reason
            ),
        )
        with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf8") as f:
            f.write("    " + json.dumps(result, ensure_ascii=False) + "\n")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    preflight()
