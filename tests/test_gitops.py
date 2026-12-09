"""gitops sobre un repo temporal con remoto bare; gh simulado. Nunca toca main."""
import subprocess
from types import SimpleNamespace

import pytest

from fake_gh import FakeGh
from mas import gitops
from mas.gitops import GitOps, GitOpsError


def git(repo, *args):
    r = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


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


def test_wait_ci_marks_missing_run(env):
    env.fake.runs = [""]
    res = env.ops.wait_ci("phase/F1")
    assert res.missing and not res.ok
    env.fake.watch_code = 1
    env.fake.runs = ["5"]
    res = env.ops.wait_ci("phase/F1")
    assert not res.missing and not res.ok


# ---------- M6: base origin/main, espera del merge, resumen del diff ----------

def test_start_phase_branches_from_remote_main_after_fetch(env):
    # alguien fusiona un PR en origin/main mientras la copia local de main se queda atrás
    other = env.repo.parent / "otro"
    git(env.repo.parent, "clone", "-q", str(env.remote), str(other))
    for k, v in (("user.email", "t@t"), ("user.name", "t")):
        git(other, "config", k, v)
    (other / "nuevo.txt").write_text("n" + chr(10), encoding="utf-8")
    git(other, "add", "-A")
    git(other, "commit", "-q", "-m", "feat: fusion de F1")
    git(other, "push", "-q", "origin", "main")
    remote_main = git(other, "rev-parse", "HEAD")
    env.ops.start_phase("F2")
    assert git(env.repo, "rev-parse", "phase/F2") == remote_main
    assert git(env.repo, "rev-parse", "main") == env.main  # main local intacto


def test_start_phase_without_remote_falls_back_to_local_main(env):
    git(env.repo, "remote", "remove", "origin")
    env.ops.start_phase("F1")
    assert git(env.repo, "rev-parse", "phase/F1") == env.main


def test_wait_merged_polls_until_merged(env):
    env.fake.states = ["OPEN", "OPEN", "MERGED"]
    sleeps = []
    env.ops._sleep = sleeps.append
    assert env.ops.wait_merged("F1", merge_poll_s=7) is True
    assert sleeps == [7, 7]


def test_wait_merged_raises_if_pr_closed_unmerged(env):
    env.fake.states = ["OPEN", "CLOSED"]
    with pytest.raises(GitOpsError, match="cerró"):
        env.ops.wait_merged("F1", merge_poll_s=1)


def test_wait_merged_stops_when_asked(env):
    env.fake.states = ["OPEN"]
    calls = []
    assert env.ops.wait_merged("F1", merge_poll_s=1, stop=lambda: calls.append(1) or len(calls) > 2) is False


def test_diff_stat_against_phase_branch(env):
    env.ops.start_phase("F1")
    env.ops.start_step("F1-1", "F1")
    edit(env)
    env.ops.commit("feat: b")
    assert "b.txt" in env.ops.diff_stat("phase/F1")


def test_failed_run_with_no_jobs_is_a_workflow_error_not_a_test_failure(env):
    env.fake.watch_code = 1
    env.fake.job_count = 0
    res = env.ops.wait_ci("phase/F1")
    assert not res.ok and res.workflow_error and not res.missing
    assert "workflow" in res.output.lower()


def test_failed_run_with_jobs_is_a_normal_failure(env):
    env.fake.watch_code = 1
    env.fake.job_count = 2
    res = env.ops.wait_ci("phase/F1")
    assert not res.ok and not res.workflow_error


def test_green_run_does_not_ask_for_its_jobs(env):
    assert env.ops.wait_ci("phase/F1").ok
    assert not any(c[1:3] == ["run", "view"] for c in env.fake.calls)


# ---------- la CI se sigue por el commit exacto (head SHA) ----------

def listed_commits(env):
    return [c[c.index("--commit") + 1] for c in env.fake.calls if c[1:3] == ["run", "list"] and "--commit" in c]


def test_wait_ci_follows_the_run_of_the_exact_head_commit(env):
    env.ops.start_phase("F1")
    edit(env)
    sha = env.ops.commit("feat: b")
    assert env.ops.wait_ci("phase/F1").ok
    assert listed_commits(env) == [sha]


def test_wait_ci_can_be_given_the_commit_explicitly(env):
    env.ops.start_phase("F1")
    edit(env)
    env.ops.commit("feat: b")
    env.ops.wait_ci("phase/F1", sha="abc123")
    assert listed_commits(env) == ["abc123"]


def test_cancelled_run_is_not_a_failure_it_waits_for_the_one_of_the_current_commit(env):
    env.ops.start_phase("F1")
    edit(env)
    env.ops.commit("feat: b")
    env.fake.runs = ["10", "11"]
    env.fake.watch_codes = [1, 0]
    env.fake.conclusions = ["cancelled", "success"]
    res = env.ops.wait_ci("phase/F1")
    assert res.ok and not res.workflow_error and not res.missing
    assert [c[3] for c in env.fake.calls if c[1:3] == ["run", "watch"]] == ["10", "11"]


def test_when_a_newer_commit_cancels_the_run_it_follows_the_new_head(env):
    env.ops.start_phase("F1")
    edit(env)
    first = env.ops.commit("feat: b")
    second = []

    def push_newer():
        if not second:
            edit(env, "c.txt", "c\n")
            second.append(env.ops.commit("fix: c"))
    env.fake.on_watch = push_newer
    env.fake.runs = ["10", "11"]
    env.fake.watch_codes = [1, 0]
    env.fake.conclusions = ["cancelled", "success"]
    assert env.ops.wait_ci("phase/F1").ok
    assert listed_commits(env) == [first, second[0]]


def test_cancelled_run_with_no_newer_one_ends_as_missing_not_as_a_failure(env):
    env.ops.start_phase("F1")
    edit(env)
    env.ops.commit("feat: b")
    env.fake.watch_codes = [1]
    env.fake.conclusions = ["cancelled"]
    res = env.ops.wait_ci("phase/F1")
    assert res.missing and not res.ok and not res.workflow_error and "cancelada" in res.output


def test_real_failure_after_a_cancelled_run_is_still_a_failure(env):
    env.ops.start_phase("F1")
    edit(env)
    env.ops.commit("feat: b")
    env.fake.runs = ["10", "11"]
    env.fake.watch_codes = [1, 1]
    env.fake.conclusions = ["cancelled", "failure"]
    res = env.ops.wait_ci("phase/F1")
    assert not res.ok and not res.missing and not res.workflow_error


# ---------- rama de paso desfasada ----------

def _advance_phase(env, name="p.txt"):
    env.ops.start_phase("F1")
    edit(env, name, "p\n")
    env.ops.commit("feat: avanza la fase")
    return git(env.repo, "rev-parse", "phase/F1")


def test_start_step_recreates_stale_branch_without_own_commits(env):
    env.ops.start_phase("F1")
    env.ops.start_step("F1-1", "F1")
    tip = _advance_phase(env)
    env.ops.start_step("F1-1", "F1")
    assert env.ops.current_branch() == "step/F1-1"
    assert git(env.repo, "rev-parse", "step/F1-1") == tip


def test_start_step_rebases_stale_branch_with_own_commits(env):
    env.ops.start_phase("F1")
    env.ops.start_step("F1-1", "F1")
    edit(env, "s.txt", "s\n")
    env.ops.commit("feat: propio")
    tip = _advance_phase(env)
    env.ops.start_step("F1-1", "F1")
    assert env.ops.current_branch() == "step/F1-1"
    git(env.repo, "merge-base", "--is-ancestor", tip, "step/F1-1")
    assert (env.repo / "s.txt").exists() and (env.repo / "p.txt").exists()
    assert git(env.repo, "rev-list", "--count", f"{tip}..step/F1-1") == "1"


def test_start_step_stale_conflict_blocks_and_touches_nothing(env):
    env.ops.start_phase("F1")
    env.ops.start_step("F1-1", "F1")
    edit(env, "c.txt", "paso\n")
    env.ops.commit("feat: propio")
    step_tip = git(env.repo, "rev-parse", "step/F1-1")
    _advance_phase(env, "c.txt")
    phase_tip = git(env.repo, "rev-parse", "phase/F1")
    with pytest.raises(GitOpsError, match="rama de paso desfasada"):
        env.ops.start_step("F1-1", "F1")
    assert git(env.repo, "rev-parse", "step/F1-1") == step_tip
    assert git(env.repo, "rev-parse", "phase/F1") == phase_tip
    assert git(env.repo, "status", "--porcelain") == ""
    assert not (env.repo / ".git" / "rebase-merge").exists()


def test_start_step_stale_while_on_the_step_branch(env):
    env.ops.start_phase("F1")
    env.ops.start_step("F1-1", "F1")
    tip = _advance_phase(env)
    git(env.repo, "checkout", "-q", "step/F1-1")
    env.ops.start_step("F1-1", "F1")
    assert git(env.repo, "rev-parse", "step/F1-1") == tip


def test_push_after_rebase_goes_to_backup_branch_without_force(env):
    env.ops.start_phase("F1")
    env.ops.start_step("F1-1", "F1")
    edit(env, "s.txt", "s\n")
    env.ops.commit("feat: propio")
    assert env.ops.push("step/F1-1") == "step/F1-1"
    old_remote = git(env.remote, "rev-parse", "step/F1-1")
    _advance_phase(env)
    env.ops.start_step("F1-1", "F1")  # rebase: la historia local ya no contiene la remota
    new_local = git(env.repo, "rev-parse", "step/F1-1")
    assert new_local != old_remote
    assert env.ops.push("step/F1-1") == "backup/F1-1-1"
    assert git(env.remote, "rev-parse", "step/F1-1") == old_remote  # intacta
    assert git(env.remote, "rev-parse", "backup/F1-1-1") == new_local
    assert env.ops.push("step/F1-1") == "backup/F1-1-2"  # no pisa la copia anterior
    assert git(env.remote, "rev-parse", "backup/F1-1-1") == new_local


def test_push_fast_forward_of_existing_step_branch_is_normal(env):
    env.ops.start_phase("F1")
    env.ops.start_step("F1-1", "F1")
    edit(env, "s.txt", "s\n")
    env.ops.commit("feat: uno")
    env.ops.push("step/F1-1")
    edit(env, "t.txt", "t\n")
    sha = env.ops.commit("feat: dos")
    assert env.ops.push("step/F1-1") == "step/F1-1"
    assert git(env.remote, "rev-parse", "step/F1-1") == sha
