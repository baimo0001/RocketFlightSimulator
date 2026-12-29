"""Audit the frozen artifacts offline. This verifies records, not physical agreement."""

import math

from score import HERE, digest, read, score


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify():
    folder = HERE / "second"
    judgement = score(folder)
    require(judgement == read(folder / "score.json"), "Archived score is stale")
    first, second = (
        read(path)["records"]
        for path in (HERE / "first.json", folder / "observations.json")
    )
    primary = {k for k in first if "/matched/" in k}
    changed = {k for k in first if first[k] != second[k]}
    require(
        len(first) == 37 and len(primary) == 7 and not changed & primary,
        "Primary replay changed",
    )
    require(judgement["curves_equal_first"], "Primary curve bytes changed")
    drift = []
    for k in sorted(changed):
        x, y = (r[k]["metrics"] for r in (first, second))
        drift.append(math.hypot(x["east_m"] - y["east_m"], x["north_m"] - y["north_m"]))

    probe = read(HERE / "attribution.json")
    require(
        probe["rfs_solver_sha256"] == read(folder / "run.json")["rfs_solver_sha256"],
        "RFS mismatch",
    )
    for name, expected in probe["sha256"].items():
        require(digest(HERE / name) == expected, f"Changed attribution input: {name}")
    require(probe["runs"] == 22 and len(probe["records"]) == 37, "Missing probes")
    for name, row in probe["records"].items():
        fixture, variant, branch = name.split("/")
        phases = row["horizontal"]
        for phase in phases.values():
            require(
                abs(math.hypot(*phase["en_m"]) - phase["distance_m"]) < 1e-10,
                f"Distance: {name}",
            )
        for i in (0, 1):
            total = sum(
                phases[p]["en_m"][i]
                for p in ("peak", "peak_to_deployment", "deployment_to_landing")
            )
            require(
                abs(total - phases["landing"]["en_m"][i]) < 1e-10, f"Phase sum: {name}"
            )
        if variant == "control":
            metrics = judgement["pairs"][f"OR/{fixture}/matched/{branch}"]["metrics"]
            require(
                row["delta_max_alpha_deg"] == metrics["max_alpha_deg"]["value"],
                f"Angle: {name}",
            )
            require(
                abs(
                    phases["landing"]["distance_m"]
                    - metrics["landing_distance_m"]["value"]
                )
                < 1e-10,
                f"Landing: {name}",
            )
    print(
        f"Archive consistent. Frozen comparison passed {judgement['passed']}/{judgement['applicable']}."
    )
    print(
        f"{len(primary)} primary tracks unchanged, {len(changed)} diagnostics changed, "
        f"maximum diagnostic landing drift {max(drift, default=0) * 1000:.3f} mm."
    )
    for pair, metric in judgement["failed"]:
        print(f"Outside limit: {pair} {metric}")


if __name__ == "__main__":
    verify()
