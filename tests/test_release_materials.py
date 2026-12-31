"""Negative controls for the release workflow, with no network access."""

import hashlib
import json
import zipfile
from pathlib import Path
from tools.ci import promotion

import pytest

from rocket import __version__
from tools.ci.release_materials import MANUALS, check_archives, check_manuals


def test_current_manuals_reference_the_version_being_packaged():
    root = Path(__file__).resolve().parents[1]
    tag = f"v{__version__}"
    notes = f"docs/releases/{tag}.md"
    assert notes in MANUALS
    title = (root / notes).read_text(encoding="utf8").splitlines()[0]
    assert title == f"# RocketFlightSimulator {__version__}"
    assert f"]({tag}.md)" in (root / "docs/releases/README.md").read_text(encoding="utf8")
    # Dev builds keep the latest real downloads, never publish invented links.
    downloads = "v4.1.0" if "本地验收版" in (root / "README.md").read_text(encoding="utf8") else tag
    for name in ("README.md", "docs/INSTALL.md"):
        text = (root / name).read_text(encoding="utf8")
        assert tag[1:] in text
        assert f"/releases/tag/{downloads})" in text
        prefix = f"/releases/download/{downloads}/"
        assert prefix + "SHA256SUMS.txt)" in text
        for label in ("Windows", "macOS-arm64", "macOS-x86_64"):
            assert f"{prefix}RocketFlightSimulator-{label}-{downloads}.zip)" in text


def test_draft_fails_in_each_bundled_document(tmp_path):
    check_manuals()
    for name in MANUALS:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(__version__, encoding="utf8")
    for name in MANUALS:
        path = tmp_path / name
        path.write_text(__version__ + " 尚未发布", encoding="utf8")
        with pytest.raises(ValueError, match="Draft"):
            check_manuals(tmp_path)
        path.write_text(__version__, encoding="utf8")


def test_installers_match_tested_digests_and_checks(tmp_path, monkeypatch):
    checked = []

    def inspect(report, *, packaged, target, candidate):
        assert packaged and report == dict(name=target) and len(candidate)==64
        checked.append(target)

    monkeypatch.setattr("tools.ci.release_materials.evaluate", inspect)
    for name in ("Windows-x64", "macOS-arm64", "macOS-x86_64"):
        label = name.split("-x64")[0]
        path = tmp_path / f"RocketFlightSimulator-{label}-v{__version__}.zip"
        system, architecture = {
            "Windows-x64": ("Windows", "AMD64"),
            "macOS-arm64": ("Darwin", "arm64"),
            "macOS-x86_64": ("Darwin", "x86_64"),
        }[name]
        executable = ("RocketFlightSimulator/RocketFlightSimulator.exe" if system == "Windows"
                      else "RocketFlightSimulator.app/Contents/MacOS/RocketFlightSimulator")
        with zipfile.ZipFile(path, "x") as bundle:
            bundle.writestr(executable, name.encode())
        folder = tmp_path / ("platform-" + name)
        folder.mkdir()
        (folder / "chart.json").write_text(json.dumps(dict(name=name)))
        (folder / "launch.json").write_text(
            json.dumps(dict(zip_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                            chart_sha256=hashlib.sha256((folder / "chart.json").read_bytes()).hexdigest(),
                            os=system, arch=architecture))
        )
        for i in [1, 2]:
            (folder / f"check-{i}.json").write_text(
                json.dumps(
                    dict(
                        platform=dict(packaged=True, version=__version__, system=system,
                                      architecture=architecture, extension=True,
                                      executable_sha256=hashlib.sha256(name.encode()).hexdigest()),
                        count=100,
                        passed=True,
                        failures=[],
                    )
                )
            )
    check_archives(tmp_path, tmp_path)
    assert checked == ["Windows-x64", "macOS-arm64", "macOS-x86_64"]
    # Even a second, valid JSON report for the same target must match the original bytes.
    (folder / "chart.json").write_text(json.dumps(dict(name=name), indent=2))
    with pytest.raises(ValueError, match="Chart report"):
        check_archives(tmp_path, tmp_path)
    (folder / "chart.json").unlink()
    with pytest.raises(FileNotFoundError):
        check_archives(tmp_path, tmp_path)
    (folder / "chart.json").write_text(json.dumps(dict(name=name)))
    original = path.read_bytes()
    path.write_bytes(b"wrong")
    with pytest.raises(ValueError):
        check_archives(tmp_path, tmp_path)
    path.write_bytes(original)
    authentic = (folder / "check-1.json").read_bytes()
    for change in (dict(executable_sha256="0"*64), dict(architecture="arm64"), dict(extension=False)):
        replaced = json.loads(authentic)
        replaced["platform"].update(change)
        for i in (1, 2):
            (folder / f"check-{i}.json").write_text(json.dumps(replaced))
        with pytest.raises(ValueError, match="executable|platform"):
            check_archives(tmp_path, tmp_path)
    (folder / "check-1.json").write_bytes(authentic)
    (folder / "check-2.json").write_text("{}")
    with pytest.raises(ValueError):
        check_archives(tmp_path, tmp_path)


def test_only_dispatch_can_publish_and_downloads_from_requested_run():
    folder = Path(".github/workflows")
    build = (folder / "release.yml").read_text(encoding="utf-8")
    assert all(x not in build for x in ("release/**", "release/v", "release_tag", "contents: write", "gh release create"))
    text = (folder / "publish-verified.yml").read_text(encoding="utf-8")
    assert "workflow_dispatch:" in text and "push:" not in text
    assert "github.ref == 'refs/heads/main'" in text
    assert "actions: read" in text
    assert text.count("run-id: ${{ inputs.run_id }}") == 2
    assert text.count("github-token: ${{ github.token }}") == 2
    assert text.index("tools.ci.promotion\n") < text.index("download-artifact")
    assert text.index("tools.ci.release_materials --archives release --checks checks") < text.index("--publish")


def test_candidate_cannot_replace_stable_release():
    args = ["--target", "example"]
    assert promotion.release_args("v4.1.0", "example", "4.1.0") == args
    assert promotion.release_args("v4.1.0rc1", "example", "4.1.0rc1") == [
        *args, "--prerelease", "--latest=false"]
    for version in ("4.1.0.dev1", "4.1.0rc0", "4.1.0rc", "4.1.0\n"):
        with pytest.raises(ValueError):
            promotion.release_args("v"+version, "example", version)
    with pytest.raises(ValueError):
        promotion.release_args("v4.1.0", "example", "4.1.0rc1")


def test_run_origin_workflow_and_main_must_all_match():
    repo = dict(full_name="org/project")
    ok = dict(id=52, run_attempt=1, event="push", path=".github/workflows/release.yml", status="completed",
              repository=repo, head_repository=repo, conclusion="success", head_sha="match")

    def check(info, main="match"):
        promotion.check_run(info, "52", "org/project", "match", main)

    check(ok)
    for key, value in dict(status="in_progress", run_attempt=2, conclusion="failure", head_sha="old", id=45,
                           path=".github/workflows/ci.yml", event="pull_request",
                           head_repository=dict(full_name="fork/project")).items():
        with pytest.raises(ValueError):
            check(dict(ok, **{key: value}))
    with pytest.raises(ValueError):
        check(ok, "new")
    for run in ("", "0", "../42", "5?x=true"):
        with pytest.raises(ValueError):
            promotion.check_remote(run, "v4.1.0", "org/project", "match")


def test_promotion_uses_an_explicit_asset_list(tmp_path, monkeypatch):
    for label in ("Windows", "macOS-arm64", "macOS-x86_64"):
        (tmp_path / f"RocketFlightSimulator-{label}-v4.1.0.zip").write_bytes(label.encode())
    extra = tmp_path / "unexpected.zip"
    extra.write_bytes(b"other")
    with pytest.raises(ValueError):
        promotion.stage(tmp_path, "v4.1.0", "example")
    extra.unlink()

    def archive(command, check, env):
        assert env["TZ"] == "UTC"
        assert check and command[-1] == "example"
        Path(command[-2].split("=", 1)[1]).write_bytes(b"source")

    monkeypatch.setattr(promotion.subprocess, "run", archive)
    def manuals(folder, tag):
        files = [folder / "Manual.zip", folder / "Tutorial.html"]
        for f in files:
            f.write_bytes(b"docs")
        return files
    monkeypatch.setattr(promotion.v42_docs, "build", manuals)
    assets = promotion.stage(tmp_path, "v4.1.0", "example")
    assert len(assets) == 7
    assert assets[-1].read_text().splitlines() == [
        hashlib.sha256(path.read_bytes()).hexdigest()+"  "+path.name for path in sorted(assets[:-1])]
