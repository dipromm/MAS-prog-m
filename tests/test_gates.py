"""Puertas: mas-check, «Hecho cuando» y diff contra la rama de fase, sobre repos temporales."""
import subprocess
import sys
from pathlib import Path

import pytest

from mas import gates

ROOT = Path(__file__).resolve().parent.parent
OK = [sys.executable, "-c", "pass"]
BAD = [sys.executable, "-c", "import sys; print('boom'); sys.exit(1)"]


def git(repo, *args):
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True, encoding="utf-8")


def write(repo, name, text):
    f = Path(repo) / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8", newline="\n")


def make_repo(tmp_path, files):
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "t@t")
    git(tmp_path, "config", "user.name", "t")
    git(tmp_path, "config", "core.autocrlf", "false")
    for name, text in files.items():
        write(tmp_path, name, text)
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "chore: base")
    git(tmp_path, "checkout", "-q", "-b", "phase/F1")
    return tmp_path


PYPROJECT = '[tool.pytest.ini_options]\nmarkers = ["fast: rapido", "slow: lento"]\naddopts = "--strict-markers"\n'
GOOD_TEST = "import pytest\n\n\n@pytest.mark.fast\ndef test_a():\n    assert 1 + 1 == 2\n"
SLOW_FAIL = "\n\n@pytest.mark.slow\ndef test_slow():\n    assert False\n"
FAST_FAIL = "\n\n@pytest.mark.fast\ndef test_roto():\n    assert 1 == 2\n"


# ---------- trim ----------

def test_trim_keeps_tail():
    text = "\n".join(f"l{i}" for i in range(100))
    assert gates.trim(text, 5).splitlines() == ["l95", "l96", "l97", "l98", "l99"]


# ---------- plan_check y herramientas requeridas ----------

def names(steps):
    return [n for n, _ in steps]


def test_plan_check_python_with_ruff(tmp_path):
    write(tmp_path, "pyproject.toml", PYPROJECT + "[tool.ruff]\nline-length = 100\n")
    steps = gates.plan_check(tmp_path)
    assert names(steps) == ["formato", "lint", "tests"]
    assert steps[0][1][:3] == ["ruff", "format", "--check"]
    assert steps[2][1][-2:] == ["-m", "fast"]
    assert [t for t, _ in gates.required_tools(tmp_path)] == ["ruff", "pytest"]


def test_plan_check_only_what_the_project_uses(tmp_path):
    write(tmp_path, "pyproject.toml", PYPROJECT)  # pytest, sin ruff
    assert names(gates.plan_check(tmp_path)) == ["tests"]
    assert [t for t, _ in gates.required_tools(tmp_path)] == ["pytest"]


def test_plan_check_without_fast_marker_runs_all(tmp_path):
    write(tmp_path, "pyproject.toml", "[tool.pytest.ini_options]\naddopts = '-q'\n")
    argv = gates.plan_check(tmp_path)[0][1]
    assert "fast" not in argv


def test_plan_check_rust(tmp_path):
    write(tmp_path, "Cargo.toml", "[package]\nname='x'\n")
    steps = gates.plan_check(tmp_path)
    assert [s[1][:2] for s in steps] == [["cargo", "fmt"], ["cargo", "clippy"], ["cargo", "test"]]
    assert [t for t, _ in gates.required_tools(tmp_path)] == ["cargo"]


def test_plan_check_empty_project_uses_nothing(tmp_path):
    assert gates.plan_check(tmp_path) == []
    assert gates.required_tools(tmp_path) == []
    g = gates.check(tmp_path)
    assert g.ok and g.skipped


def test_required_tools_tests_only_leaves_out_linters(tmp_path):
    write(tmp_path, "pyproject.toml", PYPROJECT + "[tool.ruff]\n")
    assert [t for t, _ in gates.required_tools(tmp_path, tests_only=True)] == ["pytest"]


@pytest.mark.parametrize("files, tool, motivo", [
    ({"Cargo.toml": "[package]\nname='x'\n"}, "cargo", "Cargo.toml"),
    ({"pyproject.toml": PYPROJECT + "[tool.ruff]\n"}, "ruff", "[tool.ruff]"),
    ({"ruff.toml": "line-length = 100\n"}, "ruff", "ruff.toml"),
    ({"pyproject.toml": PYPROJECT}, "pytest", "fast"),
])
def test_check_fails_when_a_tool_the_project_uses_is_missing(tmp_path, files, tool, motivo):
    for name, text in files.items():
        write(tmp_path, name, text)
    g = gates.check(tmp_path, which=lambda t: None, has_pytest=lambda: False)
    assert not g.ok and not g.skipped
    assert f"`{tool}`" in g.output and "no está instalad" in g.output and motivo in g.output


def test_check_reports_every_missing_tool_before_running_anything(tmp_path):
    write(tmp_path, "Cargo.toml", "[package]\nname='x'\n")
    write(tmp_path, "pyproject.toml", PYPROJECT + "[tool.ruff]\n")
    g = gates.check(tmp_path, which=lambda t: None, has_pytest=lambda: False)
    assert all(f"`{t}`" in g.output for t in ("cargo", "ruff", "pytest"))


def test_check_with_tools_installed_runs_the_steps(tmp_path):
    write(tmp_path, "pyproject.toml", PYPROJECT + "[tool.ruff]\n")
    seen = []
    g = gates.check(tmp_path, [("lint", OK)], tools=gates.required_tools(tmp_path),
                    which=lambda t: seen.append(t) or t, has_pytest=lambda: True)
    assert g.ok and seen == ["ruff"]


# ---------- check ----------

def test_check_passes_silently():
    g = gates.check(".", [("formato", OK), ("lint", OK), ("tests", OK)])
    assert g.ok and g.output == ""


@pytest.mark.parametrize("name", ["formato", "lint", "tests"])
def test_check_reports_each_failing_step(name):
    steps = [(n, BAD if n == name else OK) for n in ("formato", "lint", "tests")]
    g = gates.check(".", steps)
    assert not g.ok and f"[{name}]" in g.output and "boom" in g.output


def test_check_stops_at_first_failure():
    g = gates.check(".", [("formato", BAD), ("lint", [sys.executable, "-c", "print('LINT')"])])
    assert "LINT" not in g.output


def test_check_missing_executable_fails():
    g = gates.check(".", [("lint", ["no-existe-este-programa"])])
    assert not g.ok and "no se pudo ejecutar" in g.output


def test_check_real_pytest_runs_fast_only(tmp_path):
    repo = make_repo(tmp_path, {"pyproject.toml": PYPROJECT, "test_x.py": GOOD_TEST + SLOW_FAIL})
    assert gates.check(repo).ok  # el test lento no corre


def test_check_real_pytest_failure_is_trimmed(tmp_path):
    repo = make_repo(tmp_path, {"pyproject.toml": PYPROJECT, "test_x.py": GOOD_TEST + FAST_FAIL})
    g = gates.check(repo)
    assert not g.ok and "test_roto" in g.output
    assert len(g.output.splitlines()) <= gates.MAX_LINES + 1


def test_check_no_tests_collected_is_ok(tmp_path):
    repo = make_repo(tmp_path, {"pyproject.toml": PYPROJECT})
    assert gates.check(repo).ok


# ---------- bin/mas-check y bin/mas-test ----------

def run_bin(name, cwd, *args):
    return subprocess.run([sys.executable, str(ROOT / "bin" / name), *args], cwd=cwd,
                          capture_output=True, text=True, encoding="utf-8")


def test_bin_prints_nothing_on_success(tmp_path):
    repo = make_repo(tmp_path, {"pyproject.toml": PYPROJECT, "test_x.py": GOOD_TEST})
    for name in ("mas-check", "mas-test"):
        r = run_bin(name, repo)
        assert r.returncode == 0 and r.stdout == "" and r.stderr == "", (name, r.stdout, r.stderr)


def test_bin_prints_only_failures(tmp_path):
    repo = make_repo(tmp_path, {"pyproject.toml": PYPROJECT, "test_x.py": GOOD_TEST + FAST_FAIL})
    for name in ("mas-check", "mas-test"):
        r = run_bin(name, repo)
        assert r.returncode == 1 and "test_roto" in r.stdout


def test_mas_test_passes_args_through(tmp_path):
    repo = make_repo(tmp_path, {"pyproject.toml": PYPROJECT, "test_x.py": GOOD_TEST + SLOW_FAIL})
    assert run_bin("mas-test", repo, "-m", "fast").returncode == 0
    r = run_bin("mas-test", repo)  # sin args corre todo, también lo lento
    assert r.returncode == 1 and "test_slow" in r.stdout


def test_bin_wrappers_exist():
    for f in ("mas-check", "mas-test", "mas-check.cmd", "mas-test.cmd"):
        assert (ROOT / "bin" / f).is_file()


# ---------- «Hecho cuando» ----------

def test_done_commands_extracts_only_commands():
    text = ("`python -m x status` lista todo, `engine-cli registry check` carga, "
            "el fichero `spec/benchmark.md`, `git push` y `pytest <ruta>`.")
    assert gates.done_commands(text) == ["python -m x status", "engine-cli registry check"]


def test_run_done_passes_and_fails(tmp_path):
    ok = gates.run_done(tmp_path, 'Sale `python -c "print(1)"` bien.')
    assert ok.ok and not ok.skipped
    bad = gates.run_done(tmp_path, "Hecho si `python -c \"import sys; print('no'); sys.exit(3)\"`.")
    assert not bad.ok and "sale con 3" in bad.output and "no" in bad.output


def test_run_done_stops_at_first_failing_command(tmp_path):
    g = gates.run_done(tmp_path, "`python -c \"raise SystemExit(1)\"` y `python -c \"print('SEGUNDO')\"`")
    assert not g.ok and "SEGUNDO" not in g.output


def test_run_done_without_command_is_skipped(tmp_path):
    g = gates.run_done(tmp_path, "La CI está en verde.")
    assert g.ok and g.skipped


# ---------- contrato de comprobación (plan.md) ----------

PLAN = """## Tests a escribir
- test_x: algo
## Comprobación
Ejecuta esto:
```bash
# comentario
python -c "print('uno')"
python -c "print('dos')"
```
## Riesgos
- ninguno
"""


def test_plan_commands_reads_code_block_of_the_section():
    assert gates.plan_commands(PLAN) == ["python -c \"print('uno')\"", "python -c \"print('dos')\""]


def test_plan_commands_ignores_code_blocks_of_other_sections():
    text = "## Ficheros\n```\npython -c \"pass\"\n```\n## Comprobación\n```\npytest -q\n```\n"
    assert gates.plan_commands(text) == ["pytest -q"]


def test_plan_commands_missing_section_is_none_and_empty_block_is_empty():
    assert gates.plan_commands("## Riesgos\n- x\n") is None
    assert gates.plan_commands("## Comprobación\nsin bloque\n") == []
    assert gates.plan_commands("## Comprobación\n```\n# solo comentario\n```\n") == []


def test_plan_commands_accepts_heading_without_accent_and_any_case():
    assert gates.plan_commands("## comprobacion\n```\npytest\n```\n") == ["pytest"]


def test_run_done_runs_the_plan_commands(tmp_path):
    g = gates.run_done(tmp_path, "La CI en verde.", plan=PLAN)
    assert g.ok and not g.skipped and not g.fault


def test_run_done_plan_commands_win_over_ficha_backticks(tmp_path):
    ficha = "Sale `python -c \"raise SystemExit(9)\"`."
    assert gates.run_done(tmp_path, ficha, plan=PLAN).ok


def test_run_done_plan_command_failure_is_reported(tmp_path):
    plan = "## Comprobación\n```\npython -c \"import sys; print('rojo'); sys.exit(4)\"\n```\n"
    g = gates.run_done(tmp_path, "", plan=plan)
    assert not g.ok and not g.fault and "sale con 4" in g.output and "rojo" in g.output


def test_run_done_missing_section_is_a_planner_fault(tmp_path):
    ficha = "Sale `python -c \"pass\"`."  # el respaldo NO se usa si hay plan.md sin sección
    g = gates.run_done(tmp_path, ficha, plan="## Riesgos\n- x\n")
    assert not g.ok and g.fault == "planner" and "## Comprobación" in g.output


def test_run_done_empty_section_is_a_planner_fault(tmp_path):
    g = gates.run_done(tmp_path, "", plan="## Comprobación\n```\n```\n")
    assert not g.ok and g.fault == "planner"


def test_run_done_forbidden_command_in_plan_is_a_planner_fault(tmp_path):
    g = gates.run_done(tmp_path, "", plan="## Comprobación\n```\ngit push origin main\n```\n")
    assert not g.ok and g.fault == "planner" and "git push" in g.output


@pytest.mark.parametrize("cmd", [
    "gh run list", "gh pr checks 7", "git fetch origin", "git fetch", "git diff --exit-code schema/card.schema.json",
    "git diff --stat --exit-code", "curl -s https://x.io", "wget https://x.io/a", "pip download torch",
    "pytest -q && gh run watch", "git push origin x",
])
def test_plan_fault_rejects_network_and_pre_commit_commands(cmd):
    fault = gates.plan_fault(f"## Comprobación\n```bash\n{cmd}\n```\n")
    assert fault and "prohibido" in fault, cmd


@pytest.mark.parametrize("cmd", [
    "pytest -q", "cargo test --workspace", "git diff --stat", "python -c \"print('gh es un nombre')\"",
    "python scripts/ghost.py", "pip install -e . --no-deps", "git status --short",
])
def test_plan_fault_allows_local_deterministic_commands(cmd):
    assert gates.plan_fault(f"## Comprobación\n```bash\n{cmd}\n```\n") is None, cmd


def test_run_done_falls_back_to_ficha_only_without_plan(tmp_path):
    g = gates.run_done(tmp_path, 'Sale `python -c "print(1)"`.', plan=None)
    assert g.ok and not g.skipped


# ---------- integridad tras roles de solo lectura ----------

def test_integrity_passes_when_nothing_changed(tmp_path):
    repo = make_repo(tmp_path, {"a.txt": "x\n"})
    before = gates.snapshot(repo)
    assert gates.check_integrity(repo, before, "planner").ok


def test_integrity_ignores_runs_dir(tmp_path):
    repo = make_repo(tmp_path, {"a.txt": "x\n"})
    before = gates.snapshot(repo)
    write(repo, "runs/F1-1/plan.md", "plan\n")
    assert gates.check_integrity(repo, before, "reviewer").ok


@pytest.mark.parametrize("role", ["planner", "reviewer", "summarizer"])
def test_integrity_detects_edited_untracked_and_deleted_files(tmp_path, role):
    repo = make_repo(tmp_path, {"a.txt": "x\n", "b.txt": "y\n"})
    before = gates.snapshot(repo)
    write(repo, "a.txt", "cambiado\n")
    write(repo, "nuevo.txt", "z\n")
    (repo / "b.txt").unlink()
    g = gates.check_integrity(repo, before, role)
    assert not g.ok and all(f in g.output for f in ("a.txt", "nuevo.txt", "b.txt"))


def test_integrity_detects_new_commit(tmp_path):
    repo = make_repo(tmp_path, {"a.txt": "x\n"})
    before = gates.snapshot(repo)
    write(repo, "a.txt", "otro\n")
    git(repo, "commit", "-q", "-am", "feat: cuela un commit")
    g = gates.check_integrity(repo, before, "summarizer")
    assert not g.ok and "HEAD" in g.output


def test_integrity_detects_branch_switch(tmp_path):
    repo = make_repo(tmp_path, {"a.txt": "x\n"})
    before = gates.snapshot(repo)
    git(repo, "checkout", "-q", "-b", "step/F1-1")  # mismo commit, otra rama
    g = gates.check_integrity(repo, before, "reviewer")
    assert not g.ok and "rama" in g.output


def test_integrity_runs_lookalike_is_not_ignored(tmp_path):
    repo = make_repo(tmp_path, {"a.txt": "x\n"})
    before = gates.snapshot(repo)
    write(repo, "runs2/x.txt", "x\n")
    write(repo, "src/runs/x.txt", "x\n")
    g = gates.check_integrity(repo, before, "planner")
    assert not g.ok and "runs2" in g.output and "src/runs" in g.output


def test_integrity_is_not_applied_to_implementer(tmp_path):
    repo = make_repo(tmp_path, {"a.txt": "x\n"})
    before = gates.snapshot(repo)
    write(repo, "a.txt", "cambiado\n")
    g = gates.check_integrity(repo, before, "implementer")
    assert g.ok and g.skipped


# ---------- lista de ficheros protegidos: una sola fuente ----------

def _load_protect():
    import importlib.util
    spec = importlib.util.spec_from_file_location("protect", ROOT / "plugin" / "hooks" / "protect.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_protected_list_has_a_single_source():
    import json
    import yaml
    src = json.loads((ROOT / "plugin" / "protected.json").read_text(encoding="utf-8"))
    protect = _load_protect()
    assert gates.load_protected() == src == protect.load_protected()
    assert gates.PROTECTED == src and protect.PROTECTED == src
    assert {"data", ".github", "IA_OWL"} <= set(src)
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    assert "protected" not in cfg.get("gates", {})  # no se duplica en config.yaml
    assert (ROOT / cfg["paths"]["protected"]).resolve() == (ROOT / "plugin" / "protected.json").resolve()


def test_gates_uses_the_given_protected_list(tmp_path):
    repo = make_repo(tmp_path, {"README.md": "x\n"})
    write(repo, "data/x.json", "{}\n")
    assert not gates.check_diff(repo, "phase/F1").ok
    assert gates.check_diff(repo, "phase/F1", protected=["secreto"]).ok


def test_protect_hook_cannot_load_a_missing_list(tmp_path):
    with pytest.raises(OSError):
        _load_protect().load_protected(tmp_path / "no-existe.json")


# ---------- análisis del diff ----------

def diff_for(tmp_path, base_files, edit):
    repo = make_repo(tmp_path, base_files)
    edit(repo)
    return gates.check_diff(repo, "phase/F1")


def test_diff_clean_change_passes(tmp_path):
    g = diff_for(tmp_path, {"test_a.py": "def test_a():\n    assert 1\n"},
                 lambda r: write(r, "test_a.py", "def test_a():\n    assert 1\n\ndef test_b():\n    assert 2\n"))
    assert g.ok and g.output == ""


@pytest.mark.parametrize("line", [
    "@pytest.mark.skip(reason='x')", "@pytest.mark.skipif(True, reason='x')", "@pytest.mark.xfail",
    "    pytest.skip('x')", "    pytest.xfail('x')", "@unittest.skip('x')", "#[ignore]", '#[ignore = "lento"]',
])
def test_diff_rejects_new_skip_xfail_ignore(tmp_path, line):
    base = {"t.py": "def test_a():\n    assert 1\n"}
    g = diff_for(tmp_path, base, lambda r: write(r, "t.py", f"{line}\ndef test_a():\n    assert 1\n"))
    assert not g.ok and "skip/xfail/ignore nuevo" in g.output


def test_diff_rejects_skip_in_new_untracked_file(tmp_path):
    g = diff_for(tmp_path, {"a.txt": "x\n"}, lambda r: write(r, "tests/t.rs", "#[ignore]\nfn t() {}\n"))
    assert not g.ok and "t.rs" in g.output


def test_diff_allows_existing_skip_untouched(tmp_path):
    base = {"t.py": "import pytest\n\n@pytest.mark.skip\ndef test_a():\n    assert 1\n"}
    g = diff_for(tmp_path, base, lambda r: write(r, "t.py", base["t.py"] + "\ndef test_b():\n    assert 2\n"))
    assert g.ok


def test_diff_rejects_deleted_assert(tmp_path):
    base = {"t.py": "def test_a():\n    assert 1\n    assert 2\n"}
    g = diff_for(tmp_path, base, lambda r: write(r, "t.py", "def test_a():\n    assert 1\n"))
    assert not g.ok and "asserts borrados en t.py" in g.output


def test_diff_rejects_deleted_assert_macros_and_files(tmp_path):
    base = {"a.rs": "fn t() {\n    assert_eq!(1, 1);\n}\n", "b.py": "assert True\n"}

    def edit(r):
        write(r, "a.rs", "fn t() {\n}\n")
        (r / "b.py").unlink()
    g = diff_for(tmp_path, base, edit)
    assert not g.ok and "a.rs" in g.output and "b.py" in g.output


def test_diff_allows_rewritten_assert(tmp_path):
    base = {"t.py": "def test_a():\n    assert f(1) == 2\n"}
    g = diff_for(tmp_path, base, lambda r: write(r, "t.py", "def test_a():\n    assert f(1) == 2, 'msg'\n"))
    assert g.ok


def test_diff_allows_rename_with_asserts(tmp_path):
    base = {"t.py": "def test_a():\n    assert 1\n    assert 2\n    assert 3\n"}
    assert diff_for(tmp_path, base, lambda r: (r / "t.py").rename(r / "test_renamed.py")).ok


def test_diff_removed_dash_dash_line_is_not_a_header(tmp_path):
    # La línea borrada "-- assert algo" aparece en el diff como "--- assert algo".
    base = {"q.sql": "select 1;\n-- assert algo\nselect 2;\n"}
    g = diff_for(tmp_path, base, lambda r: write(r, "q.sql", "select 1;\nselect 2;\n"))
    assert not g.ok and "q.sql" in g.output  # el assert borrado sigue atribuido a q.sql


@pytest.mark.parametrize("path", ["data/MANIFEST.json", "IA_OWL/o.rdf", "IA_JSON/x.json",
                                  "mazos/bloomburrow_jsonld/c.json", ".github/workflows/ci.yml"])
def test_diff_rejects_protected_paths(tmp_path, path):
    g = diff_for(tmp_path, {"README.md": "x\n"}, lambda r: write(r, path, "{}\n"))
    assert not g.ok and "fichero protegido" in g.output and path in g.output


def test_diff_rejects_deleting_protected_file(tmp_path):
    g = diff_for(tmp_path, {"data/m.json": "{}\n"}, lambda r: (r / "data" / "m.json").unlink())
    assert not g.ok and "data/m.json" in g.output


def test_diff_protected_does_not_match_lookalike(tmp_path):
    g = diff_for(tmp_path, {"README.md": "x\n"}, lambda r: write(r, "database/x.txt", "x\n"))
    assert g.ok


def test_diff_is_against_phase_branch_not_main(tmp_path):
    repo = make_repo(tmp_path, {"t.py": "def test_a():\n    assert 1\n    assert 2\n"})
    write(repo, "t.py", "def test_a():\n    assert 1\n")  # ya aceptado en la fase
    git(repo, "commit", "-q", "-am", "test: quita un assert")
    git(repo, "checkout", "-q", "-b", "step/F1-1")
    write(repo, "t.py", "def test_a():\n    assert 1\n\ndef test_b():\n    pass\n")
    assert gates.check_diff(repo, "phase/F1").ok
    assert not gates.check_diff(repo, "main").ok


def test_diff_unknown_base_raises(tmp_path):
    repo = make_repo(tmp_path, {"a.txt": "x\n"})
    with pytest.raises(gates.GateError):
        gates.check_diff(repo, "no-existe")


def test_target_python_is_used_for_pytest_when_configured(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    monkeypatch.delenv("MAS_TARGET_PYTHON", raising=False)
    assert dict(gates.plan_check(tmp_path))["tests"][0] == sys.executable
    monkeypatch.setenv("MAS_TARGET_PYTHON", "/otro/venv/bin/python")
    assert dict(gates.plan_check(tmp_path))["tests"][0] == "/otro/venv/bin/python"


def test_pytest_presence_is_checked_in_the_target_python(monkeypatch):
    monkeypatch.setenv("MAS_TARGET_PYTHON", sys.executable)
    assert gates._has_pytest() is True
    monkeypatch.setenv("MAS_TARGET_PYTHON", sys.executable + "-no-existe")
    assert gates._has_pytest() is False


def test_protected_touched_excuses_the_allowed_paths_only():
    paths = [".github/workflows/ci.yml", ".github/CODEOWNERS", "data/x.json", "src/a.py"]
    assert gates.protected_touched(paths, ["data", ".github"]) == paths[:3]
    assert gates.protected_touched(paths, ["data", ".github"], allow=[".github/workflows/"]) == paths[1:3]
    assert gates.protected_touched(paths, ["data", ".github"], allow=["data/", ".github"]) == []


def test_analyze_diff_reports_protected_files_unless_allowed():
    diff = ("diff --git a/data/x.json b/data/x.json\n--- a/data/x.json\n+++ b/data/x.json\n@@ -1 +1 @@\n-a\n+b\n")
    assert gates.analyze_diff(diff, ["data"]) == ["fichero protegido modificado: data/x.json"]
    assert gates.analyze_diff(diff, ["data"], allow=["data/"]) == []


def test_diff_ignores_phase_commits_the_step_branch_lacks(tmp_path):
    """Caso F3-1: la fase avanzó (con tests) después de crear la rama del paso."""
    repo = make_repo(tmp_path, {"t.py": "def test_a():\n    assert 1\n"})
    git(repo, "checkout", "-q", "-b", "step/F1-1")
    git(repo, "checkout", "-q", "phase/F1")
    write(repo, "t.py", "def test_a():\n    assert 1\n    assert 2\n\ndef test_b():\n    assert 3\n")
    git(repo, "commit", "-q", "-am", "test: F0 de la fase")
    git(repo, "checkout", "-q", "step/F1-1")  # no tiene los tests nuevos de la fase
    write(repo, "n.py", "x = 1\n")
    assert gates.check_diff(repo, "phase/F1").ok


def test_diff_still_flags_own_deleted_asserts_after_phase_advanced(tmp_path):
    repo = make_repo(tmp_path, {"t.py": "def test_a():\n    assert 1\n    assert 2\n"})
    git(repo, "checkout", "-q", "-b", "step/F1-1")
    git(repo, "checkout", "-q", "phase/F1")
    write(repo, "o.py", "y = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "feat: avanza la fase")
    git(repo, "checkout", "-q", "step/F1-1")
    write(repo, "t.py", "def test_a():\n    assert 1\n")
    assert not gates.check_diff(repo, "phase/F1").ok
