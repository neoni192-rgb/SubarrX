"""Prepare or build a local SubarrX RC from a verified Git tree and CI UI."""
import argparse
import hashlib
import io
import json
import re
import subprocess
import zipfile
from pathlib import Path, PurePosixPath

REPO = "neoni192-rgb/SubarrX"
BASELINE = "76528c2fb9173442c827405b351f6baaecb37578"
BASE = "ghcr.io/lavx/bazarr@sha256:62da4872e5e37e1fc7837e5a1a5da6672a7296fedb187a45cbd25fd76a356c88"


def run(*args):
    return subprocess.check_output(args)


def api(path):
    return json.loads(run("gh", "api", path))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def safe_name(name):
    path = PurePosixPath(name)
    if (path.is_absolute() or ".." in path.parts or "\\" in name
            or ":" in name or not path.parts):
        raise ValueError("Unsafe archive member: " + name)
    return path


def extract_selected(archive, dest, selected, prefix=""):
    seen = set()
    for item in archive.infolist():
        if item.is_dir():
            continue
        path = safe_name(item.filename)
        name = path.as_posix()
        if not selected(name):
            continue
        if name in seen or (item.external_attr >> 16) & 0o170000 == 0o120000:
            raise ValueError("Duplicate or symlink archive member: " + name)
        seen.add(name)
        target = dest / prefix / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(archive.read(item))


def stamp_package_info(path, version):
    """Stamp the local release identity before hashing the build context."""
    if not re.fullmatch(r"1\.0\.0-rc\.[1-9][0-9]*", version):
        raise ValueError("Invalid local release version")
    raw = path.read_bytes()
    stamped, count = re.subn(
        rb"(?m)^packageversion=[^\r\n]*",
        ("packageversion=SubarrX v" + version).encode("ascii"),
        raw,
    )
    if count != 1:
        raise ValueError("Expected exactly one packageversion in package_info")
    path.write_bytes(stamped)



def verify_ci_identity(head, tree, pr_number, run_id, pr, workflow, merge, *, main_ci=False):
    """Return the exact artifact head, preserving both independent identity checks."""
    if pr["number"] != pr_number or pr["head"]["sha"] != head:
        raise RuntimeError("PR head mismatch")
    if pr["base"]["repo"]["full_name"] != REPO:
        raise RuntimeError("PR repository mismatch")
    if (workflow["id"] != run_id or workflow["repository"]["full_name"] != REPO
            or workflow["path"].split("@")[0] != ".github/workflows/ci.yml"):
        raise RuntimeError("Unexpected CI workflow")
    if workflow["status"] != "completed" or workflow["conclusion"] != "success":
        raise RuntimeError("Standard CI not successful")
    if merge["sha"] != pr["merge_commit_sha"] or merge["tree"]["sha"] != tree:
        raise RuntimeError("PR merge tree mismatch")
    if not main_ci:
        if workflow["event"] != "pull_request" or workflow["head_sha"] != head:
            raise RuntimeError("PR or CI head mismatch")
        if not any(p["number"] == pr_number for p in workflow["pull_requests"]):
            raise RuntimeError("CI is not associated with this PR")
        return head
    # An explicit alternative, not a fallback for a failed PR provenance check.
    # Only a completed push CI on the actual two-parent merge into this main.
    if pr["merged"] is not True or pr["state"] != "closed" or pr["base"]["ref"] != "main":
        raise RuntimeError("Expected merged PR into main")
    if [p["sha"] for p in merge["parents"]] != [pr["base"]["sha"], head]:
        raise RuntimeError("Unexpected PR merge parents")
    if (workflow["event"] != "push" or workflow["head_branch"] != "main"
            or workflow["head_repository"]["full_name"] != REPO
            or workflow["head_sha"] != merge["sha"]):
        raise RuntimeError("Expected exact merged main push CI")
    main = api(f"repos/{REPO}/branches/main")["commit"]["sha"]
    # Require the merged commit to remain in the trusted main history.
    # An unavailable local Git object is an error, not an admission.
    if subprocess.run(["git", "merge-base", "--is-ancestor", merge["sha"], main],
                      check=False).returncode != 0:
        raise RuntimeError("Merged PR not in current main history")
    if run("git", "rev-parse", merge["sha"] + "^{tree}").decode().strip() != tree:
        raise RuntimeError("Local merge tree mismatch")
    return merge["sha"]


def verify_ui_artifact(artifact, artifact_id, workflow, run_id, artifact_head, *, main_ci=False):
    if (artifact["id"] != artifact_id or artifact["name"] != "ui" or artifact["expired"] is not False
            or artifact["workflow_run"]["id"] != run_id
            or artifact["workflow_run"]["head_sha"] != artifact_head):
        raise RuntimeError("UI artifact identity mismatch")
    if main_ci:
        provenance = artifact["workflow_run"]
        if (provenance["repository_id"] != workflow["repository"]["id"]
                or provenance["head_repository_id"] != workflow["repository"]["id"]
                or provenance["head_branch"] != "main"):
            raise RuntimeError("UI artifact repository or branch mismatch")

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--head", required=True)
    parser.add_argument("--pr", required=True, type=int)
    parser.add_argument("--run", required=True, type=int)
    parser.add_argument("--artifact", required=True, type=int)
    parser.add_argument("--version", required=True)
    parser.add_argument("--created", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--build", action="store_true")
    parser.add_argument("--main-ci", action="store_true", help="Use exact merged main push CI; fetch main first")
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", args.head):
        parser.error("Use a full lowercase commit SHA")
    if not re.fullmatch(r"1\.0\.0-rc\.[1-9][0-9]*", args.version):
        parser.error("Only local 1.0.0 release candidates are enabled")
    if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", args.created):
        parser.error("Use an explicit UTC build timestamp")
    tree = run("git", "rev-parse", args.head + "^{tree}").decode().strip()
    pr = api(f"repos/{REPO}/pulls/{args.pr}")
    workflow = api(f"repos/{REPO}/actions/runs/{args.run}")
    merge = api(f"repos/{REPO}/git/commits/{pr['merge_commit_sha']}")
    artifact_head = verify_ci_identity(args.head, tree, args.pr, args.run, pr, workflow, merge,
                                       main_ci=args.main_ci)
    jobs = json.loads(run("gh", "run", "view", str(args.run), "--repo", REPO, "--json", "jobs"))["jobs"]
    if not any(j["name"] == "Frontend build" and j["conclusion"] == "success" for j in jobs):
        raise RuntimeError("Frontend build not successful")
    artifact = api(f"repos/{REPO}/actions/artifacts/{args.artifact}")
    verify_ui_artifact(artifact, args.artifact, workflow, args.run, artifact_head, main_ci=args.main_ci)
    ui = run("gh", "api", f"repos/{REPO}/actions/artifacts/{args.artifact}/zip")
    if artifact["digest"] != "sha256:" + sha(ui):
        raise RuntimeError("UI artifact digest mismatch")
    # Full tracked source, including frontend sources and the release recipe.
    # Gitlinks are recorded separately; no submodule source is built here.
    source = run("git", "-c", "core.autocrlf=false", "archive", "--format=zip", args.head)
    gitlinks = [line for line in run("git", "ls-tree", args.head).decode().splitlines()
                if line.startswith("160000 ")]
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    ctx = out / "context"
    ctx.mkdir()
    (out / "source.zip").write_bytes(source)
    (out / "ui.zip").write_bytes(ui)
    selected = {"bazarr.py", "package_info", "LICENSE", "NOTICES.md", "docker/supervisor.py",
                "release/subarrx.Dockerfile"}
    with zipfile.ZipFile(io.BytesIO(source)) as archive:
        extract_selected(archive, ctx, lambda n: n in selected or n.startswith(
            ("bazarr/", "custom_libs/", "migrations/")))
    stamp_package_info(ctx / "package_info", args.version)
    (ctx / "release/subarrx.Dockerfile").rename(ctx / "Dockerfile")
    (ctx / "release").rmdir()
    with zipfile.ZipFile(io.BytesIO(ui)) as archive:
        extract_selected(archive, ctx, lambda n: True, "ui")
    if not (ctx / "ui/index.html").is_file():
        raise RuntimeError("UI entrypoint missing")
    manifest = {f.relative_to(ctx).as_posix(): sha(f.read_bytes())
                for f in sorted(ctx.rglob("*")) if f.is_file()}
    (out / "content-sha256.json").write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    evidence = dict(head=args.head, tree=tree, merge=pr["merge_commit_sha"],
                    baseline=BASELINE, runtime=BASE, ci_run=args.run, ci_conclusion=workflow["conclusion"],
                    artifact=args.artifact, ui_sha256=sha(ui), source_sha256=sha(source),
                    ci_mode="merged_main_push" if args.main_ci else "pull_request",
                    ci_head=artifact_head, reviewed_pr=args.pr,
                    version=args.version, compatibility_version="2.7.2", created=args.created,
                    gitlinks=gitlinks, local_only=True)
    if args.build:
        tag = "subarrx:" + args.version
        subprocess.check_call(["docker", "build", "--network", "none", "--platform", "linux/amd64",
                               "--build-arg", "SOURCE_COMMIT=" + args.head,
                               "--build-arg", "BUILD_DATE=" + args.created,
                               "--build-arg", "RELEASE_VERSION=" + args.version, "--tag", tag, str(ctx)])
        evidence["image"] = run("docker", "image", "inspect", tag, "--format", "{{.Id}}").decode().strip()
    (out / "provenance.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    print(json.dumps(evidence, indent=2))


if __name__ == "__main__":
    main()
