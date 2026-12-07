"""scripts/sandbox_gitops.py: prueba de la parte de git (fase, paso, push, PR y CI) sin merge a main."""
import importlib.util
import shutil
import subprocess
from pathlib import Path

import pytest

from fake_gh import FakeGh
from mas.gitops import GitOps

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("sandbox_gitops", ROOT / "scripts" / "sandbox_gitops.py")
sandbox = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sandbox)


def git(repo, *args):
    r = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture
def repo(tmp_path):
    target, remote = tmp_path / "MAS-sandbox", tmp_path / "remote.git"
    target.mkdir()
    remote.mkdir()
    git(remote, "init", "-q", "--bare", "-b", "main")
    git(target, "init", "-q", "-b", "main")
    for k, v in (("user.email", "t@t"), ("user.name", "t"), ("core.autocrlf", "false")):
        git(target, "config", k, v)
    (target / "README.md").write_text("x\n", encoding="utf-8", newline="\n")
    git(target, "add", "-A")
    git(target, "commit", "-q", "-m", "chore: base")
    git(target, "remote", "add", "origin", str(remote))
    git(target, "push", "-q", "origin", "main")
    return target, remote


def test_runs_phase_step_push_pr_and_ci_without_touching_main(repo):
    target, remote = repo
    gh = FakeGh()
    ops = GitOps(target, run=gh, sleep=lambda s: None, poll_s=1, appear_timeout_s=2)
    main_before = git(target, "rev-parse", "main")
    result = sandbox.run(ops, target, phase="F0", step="F0-1")
    assert result["pr_url"] == "https://x/pr/7" and result["step_ci"].ok and result["phase_ci"].ok
    for b in ("phase/F0", "step/F0-1"):
        assert git(remote, "rev-parse", b)
    assert git(remote, "rev-parse", "main") == main_before == git(target, "rev-parse", "main")
    assert not [c for c in gh.calls if c[:3] == ["gh", "pr", "merge"]]
    assert [c for c in gh.calls if c[:3] == ["gh", "pr", "create"]]
    assert [c for c in gh.calls if c[:3] == ["gh", "run", "watch"]]


def test_reports_a_failing_ci(repo):
    target, _ = repo
    gh = FakeGh(watch_code=1)
    ops = GitOps(target, run=gh, sleep=lambda s: None, poll_s=1, appear_timeout_s=2)
    result = sandbox.run(ops, target, phase="F0", step="F0-1")
    assert not result["step_ci"].ok and not result["phase_ci"].ok


def test_refuses_a_repo_that_is_not_a_sandbox(tmp_path):
    with pytest.raises(SystemExit) as e:
        sandbox.guard(tmp_path / "magic")
    assert "sandbox" in str(e.value).lower()
    sandbox.guard(tmp_path / "MAS-sandbox")  # no lanza
