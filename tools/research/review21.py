"""Shared, versioned evidence for the 2.1 candidate review."""

import gzip
import json
from pathlib import Path

from tools.ci.fixed_gust import metadata
from tools.rules_dataset import digest

PROTOCOL = "a7b32c0ee3445e433f6ddc08953bbdc29168518b"
BASE = "a27240cbcdc6f97d057462b7ea8f2384044686f6"
DATA = Path(__file__).resolve().parents[2] / "validation/development/review21"


def start():
    meta = dict(metadata(), protocol=PROTOCOL, control=BASE)
    print("Frozen protocol", PROTOCOL, "run", meta, flush=True)
    return meta


def save(path, meta, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(
        dict(meta=meta, data=data, sha256=digest(data)),
        separators=(",", ":"),
        allow_nan=False,
    ).encode()
    with path.open("xb") as stream:
        stream.write(gzip.compress(raw, mtime=0))


def read(path):
    doc = json.loads(gzip.decompress(Path(path).read_bytes()))
    if (
        doc["meta"]["protocol"] != PROTOCOL
        or doc["meta"]["control"] != BASE
        or digest(doc["data"]) != doc["sha256"]
    ):
        raise ValueError("Wrong protocol or damaged archive")
    return doc["data"]
