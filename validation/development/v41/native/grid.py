"""Local cross-environment replay of the 14,000 original projects without resampling."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import gzip
import hashlib
from itertools import repeat
import json
from pathlib import Path

from tools.ci import fixed_gust as fg
from tools.ci.continuous_grid import CASES
from tools.rules_dataset import canonical

INPUTS = "dce97abd51d0cd151540a099f019c244a268aca23b7ee196e08c42551a7ba44c"


def freeze(path):
    h = hashlib.sha256()
    with gzip.open(path, "xb", compresslevel=3) as stream:
        for i in CASES:
            line = canonical(fg.project(i)) + b"\n"
            h.update(line)
            stream.write(line)
    if h.hexdigest() != INPUTS:
        raise ValueError("Use the pinned Python 3.12 runtime to generate inputs")


def projects(path):
    with gzip.open(path, "rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != INPUTS:
            raise ValueError("Frozen project mismatch")
        stream.seek(0)
        for line in stream:
            yield json.loads(line)


def replay(source, directory, reference, workers):
    # Closed shards are checked again on resume. The two solvers never read
    # each other's results. The original CI validator is used after assembly.
    data = fg.metadata()
    if data["run"] or (data["system"], data["arch"]) != fg.SYSTEMS["macOS-arm64"]:
        raise ValueError("Local Apple Silicon diagnostic only")
    output = directory / ("reference-14000.json" if reference else "native-14000.json")
    if output.exists():
        raise FileExistsError(output)
    pieces = directory / output.stem
    pieces.mkdir(exist_ok=True, parents=True)
    meta = dict(data, adaptive=reference, inputs_sha256=INPUTS)
    records, stream = [], projects(source)
    with ProcessPoolExecutor(workers) as pool:
        for offset in range(0, len(CASES), 100):
            block = CASES[offset:offset+100]
            inputs = [next(stream) for _ in block]
            part = pieces / f"{offset:05d}.json"
            if not part.exists():
                results = list(pool.map(fg.capture_project, block, inputs, repeat(reference)))
                payload = dict(meta=meta, rows=results, rows_sha256=fg.digest(results))
                temp = part.with_suffix(".partial")
                fg.write(temp, payload)
                temp.replace(part)
            segment = json.loads(part.read_bytes())
            rows = segment["rows"]
            if segment["meta"] != meta or fg.digest(rows) != segment["rows_sha256"]:
                raise ValueError(f"Mixed, changed or damaged checkpoint {offset}")
            for i, p, row in zip(block, inputs, rows, strict=True):
                if row["index"] != i or fg.digest(p) != row["project_hash"]:
                    raise ValueError(f"Input mismatch at {i}")
            records.extend(rows)
            print(len(records), "adaptive" if reference else "fixed", flush=True)
    if next(stream, None) is not None:
        raise ValueError("Unexpected extra records")
    data.update(rows=records, rows_sha256=fg.digest(records), inputs_sha256=INPUTS)
    fg.write(output, data, exclusive=True)


def check(directory):
    runs = []
    for reference, name in enumerate(("native-14000.json", "reference-14000.json")):
        record = json.loads((directory / name).read_bytes())
        if record.get("inputs_sha256") != INPUTS:
            raise ValueError("Frozen project mismatch")
        rows = fg.validate(record, "macOS-arm64", bool(reference), indices=CASES)
        runs.append((record, rows))
    (fixed, native), (adaptive, baseline) = runs
    keys = ("system", "arch", "python", "numpy", "scipy", "commit", "run")
    if any(fixed[key] != adaptive[key] for key in keys) or fixed["run"]:
        raise ValueError("Mismatched local runtimes or revisions")
    return dict(runtime={k: fixed[k] for k in keys}, inputs_sha256=INPUTS,
                fixed_rows_sha256=fixed["rows_sha256"], reference_rows_sha256=adaptive["rows_sha256"],
                comparison=fg.compare(baseline, native, indices=CASES))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("freeze", "fixed", "adaptive", "review"))
    parser.add_argument("path", type=Path)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()
    if args.mode == "freeze":
        freeze(args.path)
    elif args.mode == "review":
        result = check(args.path)
        print(json.dumps(result, indent=2, allow_nan=False))
        raise SystemExit(bool(result["comparison"]["failures"]))
    else:
        if not args.source:
            parser.error("Use --source to provide the frozen input file")
        replay(args.source, args.path, args.mode == "adaptive", args.workers)


if __name__ == "__main__":
    main()
