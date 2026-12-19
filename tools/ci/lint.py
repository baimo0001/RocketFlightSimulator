"""Run Ruff F/B across source, tools and tests. Fail on every new diagnostic."""

from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess

BASELINE = Path("validation/development/ruff_legacy.json")


def diagnostics():
    proc = subprocess.run(
        [
            "ruff",
            "check",
            "--select",
            "F,B",
            "--output-format",
            "json",
            "app.py",
            "rocket",
            "tools",
            "tests",
            "validate_matrix.py",
            "verify_openrocket.py",
        ],
        stdout=subprocess.PIPE,
    )
    if proc.returncode not in (0, 1):
        proc.check_returncode()
    for row in json.loads(proc.stdout):
        path = Path(row["filename"]).relative_to(Path.cwd())
        number = row["location"]["row"]
        source = path.read_text(encoding="utf-8").splitlines()[number - 1].strip()
        digest = hashlib.sha256((source + row["message"]).encode()).hexdigest()[:16]
        key = f"{path.as_posix()} {row['code']} {digest}"
        yield key, f"{path}:{number}: {row['code']} {row['message']}"


if __name__ == "__main__":
    known = Counter(json.loads(BASELINE.read_text()))
    errors = []
    matched = 0
    for key, message in diagnostics():
        if known[key] > 0:
            matched += 1
            known[key] -= 1
        else:
            errors.append(message)
    print(f"{matched} historical Ruff F/B diagnostics, {len(errors)} new")
    for message in errors:
        print(message)
    if errors:
        raise SystemExit(1)
