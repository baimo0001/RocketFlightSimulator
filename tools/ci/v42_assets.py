"""Check a release as a closed set, including the source tree and both manuals."""

import hashlib
import json
from pathlib import Path
import posixpath
import re
import subprocess
from urllib.parse import quote
import tarfile
import tempfile
from zipfile import ZipFile

from tools.ci.v42_policy import gates
from tools.ci.v42_timing import digest


def names(tag):
    return [
        "RocketFlightSimulator-" + name.replace(".", f"-{tag}.", 1)
        for name in gates()["H6"]["assets"]
    ]


def source_tree(path, tag, commit):
    prefix = f"RocketFlightSimulator-{tag}/"
    with ZipFile(path) as z, tempfile.TemporaryFile() as out:
        if z.comment.decode() != commit or len(z.namelist()) != len(set(z.namelist())):
            raise ValueError("Unexpected source revision or duplicate file")
        subprocess.run(
            ["git", "archive", "--format=tar", commit], stdout=out, check=True
        )
        out.seek(0)
        seen = set()
        with tarfile.open(fileobj=out, mode="r:") as archive:
            for f in archive:
                if f.isdir():
                    continue
                member = prefix + f.name
                expected = (
                    f.linkname.encode() if f.issym() else archive.extractfile(f).read()
                )
                if z.read(member) != expected:
                    raise ValueError("Source differs from tag: " + f.name)
                seen.add(member)
        if seen != {x.filename for x in z.infolist() if not x.is_dir()}:
            raise ValueError("Unexpected source file")


def verify(folder, tag, commit):
    assets = names(tag)
    checksum = gates()["H6"]["manifest"]
    if set(p.name for p in folder.iterdir()) != set(assets) | {checksum}:
        raise ValueError("Missing or extra release attachment")
    expected = "".join(f"{digest(folder / name)}  {name}\n" for name in sorted(assets))
    if (folder / checksum).read_bytes() != expected.encode():
        raise ValueError("Incomplete or mismatched checksums")
    source, manual, tutorial = assets[-3:]
    source_tree(folder / source, tag, commit)
    with ZipFile(folder / manual) as z:
        if (
            z.testzip()
            or not {"开始阅读.html", "docs/FLIGHT_LOG.html", "docs/THRUST_BATCH.html"}
            <= set(z.namelist())
            or z.read("交互教程.html") != (folder / tutorial).read_bytes()
        ):
            raise ValueError("Incomplete manual or tutorial")
    return hashlib.sha256(expected.encode()).hexdigest()


def release_body(repo, tag):
    """A release page has no docs/releases/ directory for relative links."""
    notes = Path(f"docs/releases/{tag}.md").read_text(encoding="utf8")

    def pinned(link):
        dest = posixpath.normpath(posixpath.join("docs/releases", link[1]))
        if not Path(dest).is_file() or dest.startswith("../"):
            raise ValueError("Missing release reference " + dest)
        return f"](https://github.com/{repo}/blob/{tag}/" + quote(dest) + ")"

    return re.sub(r"\]\((\.\./[^)]+)\)", pinned, notes)


def readback(repo, tag, commit, release_id, expected, draft):
    def api(path):
        return json.loads(
            subprocess.check_output(["gh", "api", f"repos/{repo}/{path}"])
        )

    release = api(f"releases/{release_id}")
    if release["tag_name"] != tag or release["draft"] != draft or release["prerelease"]:
        raise ValueError("Unexpected release state")
    notes = release_body(repo, tag)
    if release["body"].replace("\r\n", "\n").strip() != notes.strip() or (
        draft and release["target_commitish"] != commit
    ):
        raise ValueError("Draft notes or target differs from the qualified commit")
    if not draft and api("commits/" + tag)["sha"] != commit:
        raise ValueError("Published tag moved")
    assets = release["assets"]
    if sorted(a["name"] for a in assets) != sorted([*names(tag), "SHA256SUMS.txt"]):
        raise ValueError("Unexpected remote attachment set")
    with tempfile.TemporaryDirectory() as tmp:
        for a in assets:
            with (Path(tmp) / a["name"]).open("xb") as out:
                subprocess.run(
                    [
                        "gh",
                        "api",
                        "-H",
                        "Accept: application/octet-stream",
                        f"repos/{repo}/releases/assets/{a['id']}",
                    ],
                    stdout=out,
                    check=True,
                )
        if verify(Path(tmp), tag, commit) != expected:
            raise ValueError("Downloaded assets differ from staged files")
