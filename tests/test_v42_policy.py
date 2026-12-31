from copy import deepcopy
import hashlib
import json
import subprocess
from zipfile import ZipFile
import pytest
from tools.ci import v42_assets as assets, v42_policy as policy, v42_timing as timing
from tools.ci.v42_regression import assess, baseline


def test_admission_is_not_a_reroll():
    current = dict(id=12, run_number=3, head_sha="a", run_attempt=1)
    old = dict(current, id=11, run_number=2, conclusion="cancelled")
    assert policy.admission(current, [old], lambda run: [], "no runner") == [11]
    assert not policy.admission(current, [dict(old, head_sha="b")], lambda run: [], "")
    for row, jobs, reason in [
        (old, [], ""),
        (old, [dict(runner_id=54)], "before tests"),
        (
            old,
            [dict(steps=[dict(started_at="noon", conclusion="cancelled")])],
            "cancel",
        ),
        (dict(old, conclusion="failure"), [], "flaky"),
        (dict(old, conclusion="success"), [], "try again"),
        (dict(old, run_attempt=2), [], "cancel"),
    ]:
        with pytest.raises(ValueError):
            policy.admission(current, [row], lambda run, items=jobs: items, reason)
    with pytest.raises(ValueError):
        policy.admission(dict(current, run_attempt=2), [], lambda run: [], "why")


def test_h1_rejects_flips_or_motion():
    a = baseline("macOS-arm64", "grid")[:1]
    b = baseline("macOS-arm64", "v4")[:1]
    assert assess(a, a, b, b)["passed"]
    for k in ("flags", "decisions", "status", "xy", "apogee_m", "times_s"):
        c = deepcopy(a)
        if k in ("flags", "decisions"):
            c[0][k]["x"] = True
        elif k == "status":
            c[0][k] = "failed"
        elif k == "apogee_m":
            c[0][k] += 1.1e-6
        else:
            c[0][k][-1] += 1.1e-6
        assert not assess(a, c, b, b)["passed"]
    c = deepcopy(b)
    c[0]["sections"]["primary"]["peak_m"] += 1.1e-6
    assert not assess(a, a, b, c)["passed"]


def series(values):
    target = "Windows-x64"

    def run(i, role, v):
        sample = dict(
            primary=0.1, chart=v, comparison=0.2, including_comparison=max(v, 0.2)
        )
        raw = dict(
            system="Windows",
            architecture="AMD64",
            packaged=True,
            translated=False,
            unit="seconds",
            trigger="edit and immediately run",
            first_trigger_ms=500,
            warmup="after map",
            input_sha256=timing.digest(timing.FIXTURE),
            below_normal=False,
            logical_cpus=4,
            background=[dict(flights=10 + i, cpu_s=2, wall_s=4)] * 2,
            cold=sample,
            warm=[sample] * 20,
            p95=dict(chart=v),
        )
        return dict(role=role, ordinal=i, raw=raw)

    return dict(
        platform=target,
        candidate="new",
        baseline=timing.RULES["base_sha256"][target],
        gates_sha256=policy.SHA,
        series=[
            run(i, role, v)
            for i, (role, v) in enumerate(
                zip(timing.RULES["order"], values, strict=True), 1
            )
        ],
    )


def test_h5_measures_all_pairs_and_recomputes_from_raw(monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)

    def check(data):
        return timing.evaluate(
            data, packaged=True, target="Windows-x64", candidate="new"
        )

    good = series([0.4, 0.8, 0.43, 0.4, 0.4, 0.44])
    assert check(good)["candidate_ms"] == 440.0
    copied = deepcopy(good)
    copied["series"][2]["raw"] = copied["series"][1]["raw"]
    with pytest.raises(ValueError):
        check(copied)
    with monkeypatch.context() as m:
        m.setenv("GITHUB_ACTIONS", "true")
        m.setenv("GITHUB_RUN_ID", "12")
        m.setenv("GITHUB_SHA", "current")
        m.delenv("VERIFIED_RUN", raising=False)
        with pytest.raises(ValueError):
            check(dict(good, run="11", commit="current"))
        with pytest.raises(ValueError):
            check(dict(good, run="12", attempt=2, commit="current"))
        assert (
            check(dict(good, run="12", attempt=1, commit="current"))["candidate_ms"]
            == 440.0
        )
    for bad in [[0.4, 0.45, 0.47, 0.4, 0.4, 0.3], [0.6, 0.503, 0.6, 0.6, 0.6, 0.4]]:
        with pytest.raises(ValueError):
            check(series(bad))
    for change in (
        "role",
        "value",
        "append",
        "missing",
        "base",
        "ordinal",
        "raw",
        "packaged",
    ):
        d = deepcopy(good)
        r = d["series"][0]
        if change == "role":
            r["role"] = "candidate"
        if change == "value":
            r["raw"]["p95"]["chart"] = 0.3
        if change == "append":
            d["series"].append(r)
        if change == "missing":
            d["series"].pop()
        if change == "base":
            d["baseline"] = "bad"
        if change == "ordinal":
            r["ordinal"] = 2
        if change == "raw":
            r["raw"]["warm"].pop()
        if change == "packaged":
            r["raw"]["packaged"] = False
        with pytest.raises(ValueError):
            check(d)


def test_h7_status_matches_archived_cases():
    r = json.loads((policy.ROOT / "validation/development/v42/cross.json").read_bytes())
    notes = (policy.ROOT / "docs/releases/v4.2.0.md").read_text(encoding="utf8")
    assert policy.claims(notes, r)["C1"] == "通过"
    for k in ("C1", "C2", "C3"):
        with pytest.raises(ValueError):
            policy.claims(notes.replace("## " + k, "## X"), r)
    with pytest.raises(ValueError):
        policy.claims(notes + "实飞已验证", r)
    r["cases"][2]["differences"]["peak_m_pct"] = 1.01
    with pytest.raises(ValueError):
        policy.claims(notes, r)


def make_release(tmp_path):
    tag = "v4.2.0"
    names = assets.names(tag)
    assert len(names) == 6
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / "source").write_bytes(b"current")
    subprocess.run(["git", "add", "source"], cwd=repo, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@localhost",
            "commit",
            "-qm",
            "fixture",
        ],
        cwd=repo,
        check=True,
    )
    head = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=repo, text=True
    ).strip()
    release = tmp_path / "release"
    release.mkdir()
    for n in [*names[:3], names[-1]]:
        (release / n).write_bytes(n.encode())
    subprocess.run(
        [
            "git",
            "archive",
            "--format=zip",
            "--prefix=RocketFlightSimulator-v4.2.0/",
            "--output=" + str(release / names[3]),
            head,
        ],
        cwd=repo,
        check=True,
    )
    with ZipFile(release / names[4], "x") as z:
        for f in [
            "开始阅读.html",
            "docs/FLIGHT_LOG.html",
            "docs/THRUST_BATCH.html",
            "交互教程.html",
        ]:
            z.writestr(f, names[-1])
    manifest = release / "SHA256SUMS.txt"
    manifest.write_bytes(
        "".join(
            hashlib.sha256((release / f).read_bytes()).hexdigest() + "  " + f + "\n"
            for f in sorted(names)
        ).encode()
    )
    return repo, release, head, names


def test_h6_detects_manual_changes_and_unlisted_assets(tmp_path, monkeypatch):
    repo, release, head, names = make_release(tmp_path)
    monkeypatch.chdir(repo)
    assert assets.verify(release, "v4.2.0", head)
    with pytest.raises(ValueError):
        assets.verify(release, "v4.2.0", "0" * 40)
    extra = release / "extra"
    extra.touch()
    with pytest.raises(ValueError):
        assets.verify(release, "v4.2.0", head)
    extra.unlink()
    (release / names[4]).write_bytes(b"changed")
    with pytest.raises(ValueError):
        assets.verify(release, "v4.2.0", head)


def test_h6_draft_and_published_downloads_are_compared_offline(tmp_path, monkeypatch):
    tag = "v4.2.0"
    remote = "org/example"
    body = assets.release_body(remote, tag)
    assert "](../" not in body and f"/blob/{tag}/docs/FLIGHT_LOG.md" in body
    repo, folder, head, names = make_release(tmp_path)
    monkeypatch.chdir(repo)
    monkeypatch.setattr(assets, "release_body", lambda org, version: body)
    expected = assets.verify(folder, tag, head)
    files = [*names, "SHA256SUMS.txt"]
    state = dict(
        tag_name=tag,
        target_commitish=head,
        draft=True,
        prerelease=False,
        body=body,
        assets=[dict(name=n, id=i) for i, n in enumerate(files)],
    )
    response = {"releases/42": state, "commits/" + tag: dict(sha=head)}
    called = []
    run = subprocess.run

    def download(argv, **kwargs):
        if argv[0] == "git":
            return run(argv, **kwargs)
        assert argv[:4] == ["gh", "api", "-H", "Accept: application/octet-stream"]
        assert argv[4].startswith("repos/org/example/releases/assets/")
        filename = files[int(argv[4].split("/")[-1])]
        called.append(filename)
        kwargs["stdout"].write((folder / filename).read_bytes())

    def api(argv):
        assert argv[:2] == ["gh", "api"]
        return json.dumps(response[argv[2].removeprefix("repos/org/example/")]).encode()

    monkeypatch.setattr(subprocess, "run", download)
    monkeypatch.setattr(subprocess, "check_output", api)

    def read():
        assets.readback(remote, tag, head, 42, expected, state["draft"])

    read()
    state["draft"] = False
    read()
    assert called == files * 2
    for k, v in [
        ("assets", state["assets"][:-1]),
        ("body", "unapproved"),
        ("prerelease", True),
    ]:
        with monkeypatch.context() as m:
            m.setitem(state, k, v)
            with pytest.raises(ValueError):
                read()
    with monkeypatch.context() as m:
        m.setitem(response["commits/" + tag], "sha", "different")
        with pytest.raises(ValueError, match="tag moved"):
            read()
    (folder / files[0]).write_bytes(b"tampered")
    with pytest.raises(ValueError, match="checksums"):
        read()
