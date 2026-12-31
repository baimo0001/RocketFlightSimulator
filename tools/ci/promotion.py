"""Promote only the original three artifacts from a successful desktop run."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

from rocket import __version__
from tools.ci.release_materials import check_archives, check_manuals
from tools.ci.v42_policy import gates, remote_history
from tools.ci import v42_docs, v42_assets


def release_args(tag, sha, version=__version__):
    if tag != "v" + version or not re.fullmatch(r"v\d+\.\d+\.\d+(rc[1-9]\d*)?", tag):
        raise ValueError("Expected a stable or rc tag matching the source version")
    args = ["--target", sha]
    if "rc" in tag:
        args += ["--prerelease", "--latest=false"]
    return args


def check_run(info, run, repo, sha, main):
    if (
        str(info["id"]) != run
        or info["repository"]["full_name"] != repo
        or info["head_repository"]["full_name"] != repo
        or info["path"] != ".github/workflows/release.yml"
        or info["event"] not in ("push", "workflow_dispatch")
        or info.get("run_attempt") != 1
        or info["status"] != "completed"
        or info["conclusion"] != "success"
        or info["head_sha"] != sha
        or sha != main
    ):
        raise ValueError("Successful desktop run on the current main revision required")


def check_remote(run, tag, repo, sha):
    if not re.fullmatch("[1-9][0-9]*", run):
        raise ValueError("Invalid run id")

    def api(path):
        return json.loads(subprocess.check_output(["gh", "api", f"repos/{repo}/{path}"]))

    info = api("actions/runs/" + run)
    refs = api("git/matching-refs/tags/" + tag)
    if any(ref["ref"] == "refs/tags/" + tag for ref in refs) and api("commits/" + tag)["sha"] != sha:
        raise ValueError("Existing tag points to another revision")
    check_run(info, run, repo, sha, api("commits/main")["sha"])
    remote_history(info, repo, "admitted by original preflight")
    gates()


def stage(folder, tag, sha):
    names = ["Windows", "macOS-arm64", "macOS-x86_64"]
    assets = [folder / f"RocketFlightSimulator-{label}-{tag}.zip" for label in names]
    if set(folder.iterdir()) != set(assets) or any(p.is_symlink() or not p.is_file() for p in assets):
        raise ValueError("Only the three expected ZIP files may be promoted")
    source = folder / f"RocketFlightSimulator-Source-{tag}.zip"
    # ZIP timestamps follow the local zone. Match the UTC release runner on every host.
    subprocess.run(["git", "archive", "--format=zip", f"--prefix=RocketFlightSimulator-{tag}/",
                    f"--output={source}", sha], check=True, env={**os.environ, "TZ": "UTC"})
    assets.append(source)
    assets.extend(v42_docs.build(folder, tag))
    manifest = folder / "SHA256SUMS.txt"
    with manifest.open("x", encoding="utf-8", newline="\n") as out:
        for path in sorted(assets):
            with path.open("rb") as stream:
                out.write(f"{hashlib.file_digest(stream, 'sha256').hexdigest()}  {path.name}\n")
    return [*assets, manifest]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--draft-only", action="store_true")
    args = parser.parse_args()
    env = os.environ
    run, tag, repo, sha = (env[k] for k in ("VERIFIED_RUN", "RELEASE_TAG", "GITHUB_REPOSITORY", "GITHUB_SHA"))
    flags = release_args(tag, sha)
    if env["GITHUB_REF"] != "refs/heads/main" or subprocess.check_output(
        ["git", "rev-parse", "HEAD"], text=True
    ).strip() != sha:
        raise ValueError("Only the main checkout can publish")
    check_remote(run, tag, repo, sha)
    if args.publish:
        check_manuals()
        check_archives(Path("release"), Path("checks"))
        files = stage(Path("release"), tag, sha)
        expected = v42_assets.verify(Path("release"), tag, sha)
        check_remote(run, tag, repo, sha)
        def find_drafts():
            releases = json.loads(subprocess.check_output(["gh", "api", f"repos/{repo}/releases?per_page=100"]))
            return [r["id"] for r in releases if r["draft"] and r["tag_name"] == tag]

        drafts = find_drafts()
        if not drafts:
            subprocess.run(["gh", "release", "create", tag, *flags, "--draft", "--title",
                            f"RocketFlightSimulator {tag}", "--notes",
                            v42_assets.release_body(repo, tag), *files], check=True)
            drafts = find_drafts()
        release_id, = drafts
        v42_assets.readback(repo, tag, sha, release_id, expected, True)
        if not args.draft_only:
            check_remote(run, tag, repo, sha)
            subprocess.run(["gh", "api", "--method", "PATCH", f"repos/{repo}/releases/{release_id}",
                            "-F", "draft=false"], check=True, stdout=subprocess.DEVNULL)
            v42_assets.readback(repo, tag, sha, release_id, expected, False)


if __name__ == "__main__":
    main()
