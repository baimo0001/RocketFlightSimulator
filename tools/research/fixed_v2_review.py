"""Recheck the two native matrices from immutable artifacts, with no network or compilation."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from tools.ci import fixed_gust as gust, fixed_platform as frozen, gust_clock
from tools.research.review_platforms import matches

NATIVE = gust.ROOT / "native"
COMMIT = "3fccef97c9e09abbc5eeb8792e2d4001360790a7"
GRID = 50575894156
CLOCK = 50575894052


def verify_manifest():
    manifest = json.loads((NATIVE / "manifest.json").read_bytes())
    if [d["run_id"] for d in manifest] != [GRID, CLOCK]:
        raise ValueError("Unexpected run")
    for prefix, d in zip(("grid", "clock"), manifest, strict=True):
        if (
            d["commit"] != COMMIT
            or len(d["jobs"]) != 4
            or any(j["conclusion"] != "success" for j in d["jobs"])
        ):
            raise ValueError("Incorrect code or failed workflow")
        artifacts = d["artifacts"]
        if {a["name"] for a in artifacts} != {
            prefix + "-" + k for k in (*gust.PLATFORMS, "report")
        }:
            raise ValueError("Incomplete artifact set")
        for a in artifacts:
            raw = (NATIVE / (a["name"] + ".zip")).read_bytes()
            if (
                len(raw) != a["size_in_bytes"]
                or "sha256:" + sha256(raw).hexdigest() != a["digest"]
            ):
                raise ValueError(("Corrupt artifact", a["name"]))


def replay():
    verify_manifest()
    base = json.loads(frozen.LIVE_BASELINE.read_bytes())
    old = json.loads(frozen.BASELINE.read_bytes())
    if (
        base["protocol"] != gust.PROTOCOL
        or (base["system"], base["arch"]) != gust.SYSTEMS["macOS-arm64"]
    ):
        raise ValueError("Wrong v2 baseline")
    change = frozen.compare(old["rows"], base["rows"])
    if change["violations"] or not matches(
        {"protocol": gust.PROTOCOL, **change},
        json.loads((gust.ROOT / "v1_to_v2.json").read_bytes()),
    ):
        raise ValueError("Changed baseline comparison")
    flights, summaries, original = {}, {}, {}
    with TemporaryDirectory() as folder:
        for name in gust.PLATFORMS:
            with ZipFile(NATIVE / ("grid-" + name + ".zip")) as z:
                flights[name] = json.loads(z.read(name + ".json"))
                summaries[name] = json.loads(z.read(name + ".summary.json"))
                record = json.loads(z.read("frozen-" + name + ".json"))
            if (flights[name]["commit"], flights[name]["run"]) != (COMMIT, str(GRID)):
                raise ValueError("Wrong run")
            if (
                record["protocol"] != gust.PROTOCOL
                or (record["system"], record["arch"]) != gust.SYSTEMS[name]
            ):
                raise ValueError("Wrong platform")
            diff = frozen.compare(base["rows"], record["rows"])
            if diff["violations"] or not matches(diff, record["comparison"]):
                raise ValueError(("120-case drift", name))
            original[name] = diff["maximum"]
            with ZipFile(NATIVE / ("clock-" + name + ".zip")) as z:
                (Path(folder) / (name + ".json")).write_bytes(z.read(name + ".json"))
        clock = gust_clock.collect(Path(folder))
    tables = gust.report(flights)
    for name, summary in summaries.items():
        if not matches(
            summary, dict(protocol=gust.PROTOCOL, comparisons={name: tables[name]})
        ):
            raise ValueError(("Changed native summary", name))
    for key, data in (
        ("grid", dict(protocol=gust.PROTOCOL, comparisons=tables)),
        ("clock", clock),
    ):
        with ZipFile(NATIVE / (key + "-report.zip")) as z:
            if not matches(data, json.loads(z.read("report.json"))):
                raise ValueError(("Changed Linux report", key))
    if (
        any(t["failures"] for t in tables.values())
        or clock["candidate_failures"]
        or clock["retrospective_exceedances"]
    ):
        raise ValueError("At least one gate failed")
    return dict(
        protocol=gust.PROTOCOL,
        commit=COMMIT,
        frozen_120=original,
        gust_300=tables,
        compatibility_600={k: v["controls"]["new"] for k, v in clock["pairs"].items()},
    )


if __name__ == "__main__":
    print("Frozen protocol", gust.PROTOCOL, flush=True)
    print(json.dumps(replay(), indent=2, allow_nan=False))
