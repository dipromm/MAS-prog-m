"""gitops sobre un repo temporal con remoto bare; gh simulado. Nunca toca main."""
import subprocess
from types import SimpleNamespace

import pytest

from mas import gitops
from mas.gitops import GitOps, GitOpsError


def git(repo, *args):
    r = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


class FakeGh:
    """Delega git en el git real y simula gh; guarda todas las órdenes."""

    def __init__(self, runs=None, watch_code=0, pr_exists=False):
        self.calls, self.runs = [], list(runs or ["4242"])
        self.watch_code, self.pr_exists = watch_code, pr_exists

    def __call__(self, argv, cwd):
        self.calls.append(argv)
        if argv[0] == "git":
            return gitops._run(argv, cwd)
        ok = lambda out="": SimpleNamespace(returncode=0, stdout=out, stderr="")  # noqa: E731
        if argv[1:3] == ["pr", "view"]:
            return ok("https://x/pr/1") if self.pr_exists else SimpleNamespace(returncode=1, stdout="", stderr="no PR")
        if argv[1:3] == ["pr", "create"]:
            return ok("aviso\nhttps://x/pr/7\n")
        if argv[1:3] == ["run", "list"]:
            run = self.runs.pop(0) if len(self.runs) > 1 else (self.runs[0] if self.runs else "")
            return ok(run)
        if argv[1:3] == ["run", "watch"]:
            return SimpleNamespace(returncode=self.watch_code, stdout="X build", stderr="")
        raise AssertionError(f"gh inesperado: {argv}")


@pytest.fixture
def env(tmp_path):
    remote = tmp_path / "remote.git"
    repo = tmp_path / "repo"
    remote.mkdir()
    repo.mkdir()
    git(remote, "init", "-q", "--bare", "-b", "main")
    git(repo, "init", "-q", "-b", "main")
    for k, v in (("user.email", "t@t"), ("user.name", "t"), ("core.autocrlf", "false")):
        git(repo, "config", k, v)
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "chore: base")
    git(repo, "remote", "add", "origin", str(remote))
    git(repo, "push", "-q", "origin", "main")
    fake = FakeGh()
    ops = GitOps(repo, run=fake, sleep=lambda s: None, poll_s=1, appear_timeout_s=3)
    return SimpleNamespace(repo=repo, remote=remote, fake=fake, ops=ops, main=git(repo, "rev-parse", "main"))


def edit(env, name="b.txt", text="b\n"):
    (env.repo / name).write_text(text, encoding="utf-8")


# ---------- ramas ----------

def test_branch_names_are_validated():
    assert gitops.phase_branch("F3") == "phase/F3"
    assert gitops.step_branch("F3-14") == "step/F3-14"
    assert gitops.step_branch("F1-3b") == "step/F1-3b"
    for bad in ("main", "F3-1", "", "../x", "F3 x"):
        with pytest.raises(GitOpsError):
            gitops.phase_branch(bad)
    for bad in ("F3", "main", "F3-", "x/y"):
        with pytest.raises(GitOpsError):
            gitops.step_branch(bad)


def test_start_phase_and_step_create_branches_from_the_right_base(env):
    assert env.ops.start_phase("F1") == "phase/F1"
    assert env.ops.current_branch() == "phase/F1"
    env.ops.start_step("F1-1", "F1")
    assert env.ops.current_branch() == "step/F1-1"
    assert git(env.repo, "rev-parse", "step/F1-1") == env.main
    assert git(env.repo, "rev-parse", "main") == env.main


def test_start_phase_twice_reuses_branch(env):
    env.ops.start_phase("F1")
    edit(env)
    env.ops.commit("feat: algo")
    env.ops.start_phase("F1")
    assert (env.repo / "b.txt").exists()


def test_start_step_requires_phase_branch(env):
    with pytest.raises(GitOpsError, match="phase/F9"):
        env.ops.start_step("F9-1", "F9")


def test_finish_step_fast_forwards_phase_not_main(env):
    env.ops.start_phase("F1")
    env.ops.start_step("F1-1", "F1")
    edit(env)
    sha = env.ops.commit("feat: b")
    env.ops.finish_step("F1-1", "F1")
    assert env.ops.current_branch() == "phase/F1"
    assert git(env.repo, "rev-parse", "phase/F1") == sha
    assert git(env.repo, "rev-parse", "main") == env.main


# ---------- commit ----------

def test_commit_uses_repo_format_and_returns_hash(env):
    env.ops.start_phase("F1")
    edit(env)
    sha = env.ops.commit("feat(engine): añade b")
    assert sha == git(env.repo, "rev-parse", "HEAD")
    assert git(env.repo, "log", "-1", "--format=%s") == "feat(engine): añade b"
    assert env.ops.is_clean()


def test_commit_without_changes_returns_none(env):
    env.ops.start_phase("F1")
    assert env.ops.commit("feat: nada") is None


@pytest.mark.parametrize("msg", ["", "añade b", "Feat: x", "feat:x", "feat: ", "wip: x"])
def test_commit_rejects_bad_message(env, msg):
    env.ops.start_phase("F1")
    edit(env)
    with pytest.raises(GitOpsError, match="formato"):
        env.ops.commit(msg)
    assert git(env.repo, "rev-parse", "HEAD") == env.main


# ---------- main intocable ----------

def test_commit_on_main_is_refused(env):
    edit(env)
    with pytest.raises(GitOpsError, match="rama no permitida"):
        env.ops.commit("feat: b")
    assert git(env.repo, "rev-parse", "main") == env.main


def test_commit_on_foreign_branch_is_refused(env):
    git(env.repo, "checkout", "-q", "-b", "otra")
    edit(env)
    with pytest.raises(GitOpsError):
        env.ops.commit("feat: b")


@pytest.mark.parametrize("name", ["main", "master", "otra", "phase/F1/x", "step/F1", "phase/F1 "])
def test_push_and_checks_refuse_everything_but_phase_and_step(env, name):
    with pytest.raises(GitOpsError):
        env.ops.push(name)
    with pytest.raises(GitOpsError):
        env.ops.wait_ci(name)
    with pytest.raises(GitOpsError):
        gitops.check_branch(name)
    assert not any(c[:2] == ["git", "push"] for c in env.fake.calls)


def test_switch_to_main_is_refused(env):
    with pytest.raises(GitOpsError):
        env.ops._switch("main", "main")


def test_full_flow_never_pushes_main_never_merges_via_gh_never_forces(env):
    env.ops.start_phase("F1")
    env.ops.start_step("F1-1", "F1")
    edit(env)
    env.ops.commit("feat: b")
    env.ops.push("step/F1-1")
    env.ops.finish_step("F1-1", "F1")
    env.ops.push("phase/F1")
    env.ops.open_pr("F1", "F1: fase")
    env.ops.wait_ci("phase/F1")
    for c in env.fake.calls:
        assert "--force" not in c and "-f" not in c and "--force-with-lease" not in c, c
        if c[0] == "gh":
            assert c[1:3] != ["pr", "merge"] and "merge" not in c[1:3], c
        if c[:2] == ["git", "push"]:
            assert c[-1].startswith(("refs/heads/phase/", "refs/heads/step/")), c
        if c[:2] == ["git", "merge"]:
            assert c == ["git", "merge", "--ff-only", "step/F1-1"]
    assert git(env.repo, "rev-parse", "main") == env.main
    assert git(env.remote, "rev-parse", "main") == env.main


# ---------- push ----------

def test_push_publishes_only_that_branch(env):
    env.ops.start_phase("F1")
    env.ops.start_step("F1-1", "F1")
    edit(env)
    sha = env.ops.commit("feat: b")
    env.ops.push("step/F1-1")
    assert git(env.remote, "rev-parse", "step/F1-1") == sha
    assert "phase/F1" not in git(env.remote, "branch", "--list")
    assert git(env.remote, "rev-parse", "main") == env.main


def test_push_failure_raises(env):
    env.ops.start_phase("F1")
    git(env.repo, "remote", "set-url", "origin", str(env.remote.parent / "no-existe.git"))
    with pytest.raises(GitOpsError, match="falló"):
        env.ops.push("phase/F1")


# ---------- PR ----------

def test_open_pr_targets_main_from_phase_branch(env):
    url = env.ops.open_pr("F1", "F1: fase uno", "cuerpo")
    assert url == "https://x/pr/7"
    create = next(c for c in env.fake.calls if c[1:3] == ["pr", "create"])
    assert create[create.index("--base") + 1] == "main"
    assert create[create.index("--head") + 1] == "phase/F1"
    assert create[create.index("--title") + 1] == "F1: fase uno"


def test_open_pr_reuses_existing(env):
    env.fake.pr_exists = True
    assert env.ops.open_pr("F1", "t") == "https://x/pr/1"
    assert not any(c[1:3] == ["pr", "create"] for c in env.fake.calls)


def test_open_pr_rejects_bad_phase(env):
    with pytest.raises(GitOpsError):
        env.ops.open_pr("main", "t")


# ---------- CI ----------

def test_wait_ci_uses_gh_run_watch_exit_status(env):
    res = env.ops.wait_ci("phase/F1")
    assert res.ok
    watch = next(c for c in env.fake.calls if c[1:3] == ["run", "watch"])
    assert watch[3] == "4242" and "--exit-status" in watch


def test_wait_ci_reports_failure(env):
    env.fake.watch_code = 1
    res = env.ops.wait_ci("phase/F1")
    assert not res.ok and "build" in res.output


def test_wait_ci_waits_for_run_to_appear(env):
    env.fake.runs = ["", "", "99"]
    sleeps = []
    env.ops._sleep = sleeps.append
    assert env.ops.wait_ci("phase/F1").ok
    assert sleeps == [1, 1]


def test_wait_ci_gives_up_when_no_run_appears(env):
    env.fake.runs = [""]
    res = env.ops.wait_ci("phase/F1")
    assert not res.ok and "no apareció" in res.output
    assert not any(c[1:3] == ["run", "watch"] for c in env.fake.calls)
