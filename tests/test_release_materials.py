"""Negative controls for the release workflow, with no network access."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
from textwrap import dedent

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
    for name in ("README.md", "docs/INSTALL.md"):
        text = (root / name).read_text(encoding="utf8")
        assert f"/releases/tag/{tag})" in text
        prefix = f"/releases/download/{tag}/"
        assert prefix + "SHA256SUMS.txt)" in text
        for label in ("Windows", "macOS-arm64", "macOS-x86_64"):
            assert f"{prefix}RocketFlightSimulator-{label}-{tag}.zip)" in text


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


def test_installers_match_tested_digests_and_checks(tmp_path):
    for name in ("Windows-x64", "macOS-arm64", "macOS-x86_64"):
        label = name.split("-x64")[0]
        path = tmp_path / f"RocketFlightSimulator-{label}-v{__version__}.zip"
        path.write_bytes(name.encode())
        folder = tmp_path / ("platform-" + name)
        folder.mkdir()
        (folder / "launch.json").write_text(
            json.dumps(dict(zip_sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
        )
        for i in [1, 2]:
            (folder / f"check-{i}.json").write_text(
                json.dumps(
                    dict(
                        platform=dict(packaged=True, version=__version__),
                        count=100,
                        passed=True,
                        failures=[],
                    )
                )
            )
    check_archives(tmp_path, tmp_path)
    path.write_bytes(b"wrong")
    with pytest.raises(ValueError):
        check_archives(tmp_path, tmp_path)
    path.write_bytes(name.encode())
    (folder / "check-2.json").write_text("{}")
    with pytest.raises(ValueError):
        check_archives(tmp_path, tmp_path)


def test_tag_and_branch_publish_share_main_guard():
    text = Path(".github/workflows/release.yml").read_text(encoding="utf-8")
    publish = text.split("name: Publish verified downloads", 1)[1]
    assert 'if [[ "$main_sha" != "$GITHUB_SHA" ]]' in publish
    assert publish.index('main_sha="$(gh api') < publish.index("gh release create")
    assert (
        "python3 -m tools.ci.release_materials --archives release --checks checks"
        in text
    )


def release_bash():
    if os.name != "nt":
        return shutil.which("bash")
    # System32/bash.exe launches WSL and can exist with no distro installed.
    # Resolve the Bash shipped with the runner's Git for Windows instead.
    git = shutil.which("git")
    roots = [Path(git).parent.parent] if git else []
    roots.append(Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Git")
    for root in roots:
        shell = root / "bin" / "bash.exe"
        if shell.is_file():
            return str(shell)
    return None


@pytest.mark.skipif(not release_bash(), reason="Release job uses Bash")
@pytest.mark.parametrize("ref_type", ["tag", "branch"])
def test_candidate_cannot_replace_stable_release(ref_type):
    workflow = Path(".github/workflows/release.yml").read_text(encoding="utf-8")
    publish = workflow.split("name: Publish verified downloads", 1)[1]
    # Run only the version check and the argument construction, offline.
    check = publish[
        publish.index('[[ "$version"') : publish.index('release_tag="v$version"')
    ]
    args = publish[publish.index("tag_args=(") : publish.index("main_sha=")]
    snippet = (
        'set -eu\nversion="$1"\nGITHUB_REF_TYPE="$2"\nGITHUB_SHA=example\n'
        + dedent(check)
        + "\n"
        + dedent(args)
        + '\nprintf "%s\\n" "${tag_args[@]}"\n'
    )
    for version in ("3.1.0", "3.1.0rc1", "3.1.0.dev1", "3.1.0rc0"):
        result = subprocess.run(
            [release_bash(), "-c", snippet, "check", version, ref_type],
            text=True,
            capture_output=True,
        )
        if version in {"3.1.0.dev1", "3.1.0rc0"}:
            assert result.returncode != 0
            continue
        assert result.returncode == 0, result.stderr
        expected = ["--verify-tag"] if ref_type == "tag" else ["--target", "example"]
        if version.endswith("rc1"):
            expected.extend(["--prerelease", "--latest=false"])
        assert result.stdout.splitlines() == expected
