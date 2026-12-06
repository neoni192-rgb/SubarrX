"""Local release provenance: no network or production state."""
import copy
import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

SPEC = importlib.util.spec_from_file_location(
    "subarrx_release_prepare", Path(__file__).resolve().parents[2] / "release" / "prepare.py")
m = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(m)

HEAD, BASE, MERGE, TREE, MAIN = ("a"*40, "b"*40, "c"*40, "d"*40, "e"*40)
REPO = {"full_name": m.REPO, "id": 123}


@pytest.fixture
def identity():
    pr = {"number": 22, "head": {"sha": HEAD}, "base": {"sha": BASE, "ref": "main", "repo": REPO},
          "merged": True, "state": "closed", "merge_commit_sha": MERGE}
    ci = {"id": 71, "repository": REPO, "head_repository": REPO, "path": ".github/workflows/ci.yml",
          "status": "completed", "conclusion": "success", "head_sha": MERGE, "head_branch": "main",
          "event": "push", "pull_requests": []}
    merge = {"sha": MERGE, "tree": {"sha": TREE}, "parents": [{"sha": BASE}, {"sha": HEAD}]}
    return copy.deepcopy((pr, ci, merge))


def verify(identity, main_ci=True):
    with patch.object(m, "api", return_value={"commit": {"sha": MAIN}}), \
         patch.object(m.subprocess, "run", return_value=SimpleNamespace(returncode=0)), \
         patch.object(m, "run", return_value=TREE.encode()):
        return m.verify_ci_identity(HEAD, TREE, 22, 71, *identity, main_ci=main_ci)


def test_main_push_accepts_empty_pr_association_only_in_explicit_mode(identity):
    assert verify(identity) == MERGE
    with pytest.raises(RuntimeError):
        verify(identity, main_ci=False)


def test_legacy_pr_requires_association_and_success(identity):
    _, ci, _ = identity
    ci.update(event="pull_request", head_sha=HEAD, pull_requests=[{"number": 22}])
    assert verify(identity, main_ci=False) == HEAD
    ci["pull_requests"] = []
    with pytest.raises(RuntimeError, match="associated"):
        verify(identity, main_ci=False)
    ci["pull_requests"] = [{"number": 22}]
    ci["conclusion"] = "failure"
    with pytest.raises(RuntimeError, match="not successful"):
        verify(identity, main_ci=False)


@pytest.mark.parametrize("target,path,value", [
    (0, ("number",), 99),
    (0, ("head", "sha"), "f"*40),
    (0, ("base", "repo", "full_name"), "other/repo"),
    (0, ("merged",), False),
    (0, ("state",), "open"),
    (0, ("base", "ref"), "develop"),
    (0, ("base", "sha"), "f"*40),
    (0, ("merge_commit_sha",), "f"*40),
    (1, ("id",), 72),
    (1, ("repository", "full_name"), "other/repo"),
    (1, ("head_repository", "full_name"), "other/repo"),
    (1, ("path",), ".github/workflows/publish.yml"),
    (1, ("status",), "in_progress"),
    (1, ("conclusion",), "failure"),
    (1, ("event",), "workflow_dispatch"),
    (1, ("event",), "pull_request"),
    (1, ("head_branch",), "develop"),
    (1, ("head_sha",), HEAD),
    (2, ("sha",), "f"*40),
    (2, ("tree", "sha"), "f"*40),
    (2, ("parents",), [{"sha": HEAD}, {"sha": BASE}]),
    (2, ("parents",), [{"sha": HEAD}]),
])
def test_main_push_denies_identity_mismatch(identity, target, path, value):
    obj = identity[target]
    for key in path[:-1]:
        obj = obj[key]
    obj[path[-1]] = value
    with pytest.raises(RuntimeError):
        verify(identity)


@pytest.mark.parametrize("code", [1, 128])
def test_main_push_requires_local_ancestry(identity, code):
    with patch.object(m, "api", return_value={"commit": {"sha": MAIN}}), \
         patch.object(m.subprocess, "run", return_value=SimpleNamespace(returncode=code)):
        with pytest.raises(RuntimeError, match="main history"):
            m.verify_ci_identity(HEAD, TREE, 22, 71, *identity, main_ci=True)


def test_main_push_requires_local_merge_tree(identity):
    with patch.object(m, "api", return_value={"commit": {"sha": MAIN}}), \
         patch.object(m.subprocess, "run", return_value=SimpleNamespace(returncode=0)), \
         patch.object(m, "run", return_value=b"wrong"):
        with pytest.raises(RuntimeError, match="Local merge tree"):
            m.verify_ci_identity(HEAD, TREE, 22, 71, *identity, main_ci=True)


@pytest.fixture
def artifact():
    return {"id": 81, "name": "ui", "expired": False, "workflow_run": {
        "id": 71, "head_sha": MERGE, "repository_id": 123, "head_repository_id": 123,
        "head_branch": "main"}}


def test_main_artifact_exact_identity(identity, artifact):
    m.verify_ui_artifact(artifact, 81, identity[1], 71, MERGE, main_ci=True)


@pytest.mark.parametrize("path,value", [
    (("id",), 82), (("name",), "other"), (("expired",), True),
    (("workflow_run", "id"), 72), (("workflow_run", "head_sha"), HEAD),
    (("workflow_run", "repository_id"), 456), (("workflow_run", "head_repository_id"), 456),
    (("workflow_run", "head_branch"), "develop"),
])
def test_main_artifact_rejects_mismatch(identity, artifact, path, value):
    obj = artifact
    for key in path[:-1]:
        obj = obj[key]
    obj[path[-1]] = value
    with pytest.raises(RuntimeError):
        m.verify_ui_artifact(artifact, 81, identity[1], 71, MERGE, main_ci=True)
