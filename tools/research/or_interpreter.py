"""Repeat the original Java batches twice with interpreted execution."""

import argparse
import os
from pathlib import Path
from unittest.mock import patch

from tools.research import gust_external as external
from tools.rules_dataset import digest
from tools.rail_manifest import sha
from tools.research.review21 import DATA, read, save, start


CSV_NAMES = ("summary", "events", "states", "deployment-states", "rail")


def attach_csv(batch, folder):
    for row in batch["rows"]:
        base = folder / row["id"]
        row["csv"] = {k: sha(base / (k + ".csv")) for k in CSV_NAMES}
        if row["csv"]["deployment-states"] != row["log_sha256"]:
            raise ValueError("Deployment log changed")


def run(jar, output, workers):
    meta = start()
    protocol, _, entries, _ = external.inputs()
    original = external.pack_external

    def with_csv(entries, actual, folder):
        batch = original(entries, actual, folder)
        attach_csv(batch, folder)
        return batch

    with (
        patch.dict(os.environ, {"JAVA_TOOL_OPTIONS": "-Xint"}),
        patch.object(external, "pack_external", with_csv),
    ):
        rows = external.run_external(jar.resolve(), entries, protocol, workers)
    for batch in rows.values():
        if (
            "-Xint" not in batch["runtime"]["jdk"]
            or "interpreted mode" not in batch["runtime"]["jdk"]
        ):
            raise ValueError("Unverified JVM execution mode")
    save(output, dict(meta, workers=workers, options="-Xint"), rows)


def analyze(batches):
    _, original, entries, snapshot = external.inputs()
    cases = list(external.pairs(entries, original, snapshot, batches))
    for batch in batches.values():
        version = batch["runtime"]["jdk"]
        if "-Xint" not in version or "interpreted mode" not in version:
            raise ValueError("Missing interpreter record")
    drift = external.repeat_drift(batches)
    pairs = [(r["repeat_1"], r["repeat_2"]) for _, _, r in cases]
    # Canonical decimal tokens preserve signed zero and round-trip binary64.
    # Hashing the deployment log separately checks the original file bytes.
    for key in ("events", "state", "reference", "log_sha256"):
        drift["changed_" + key] = sum(
            digest(a[key]) != digest(b[key]) for a, b in pairs
        )
    drift["changed_rows"] = sum(digest(a) != digest(b) for a, b in pairs)
    drift["changed_csv"] = {
        key: sum(a["csv"][key] != b["csv"][key] for a, b in pairs) for key in CSV_NAMES
    }
    for first, second in pairs:
        if any(
            row["csv"]["deployment-states"] != row["log_sha256"]
            for row in (first, second)
        ):
            raise ValueError("Inconsistent deployment logs")
    drift["cases"] = len(pairs)
    return drift


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--jar", type=Path)
    cli.add_argument("--output", type=Path, default=DATA / "interpreter.json.gz")
    cli.add_argument("--workers", type=int, default=4)
    args = cli.parse_args()
    if args.jar:
        run(args.jar, args.output, args.workers)
    print(analyze(read(args.output)))
