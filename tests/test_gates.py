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


# ---------- plan_check ----------

def test_plan_check_python_with_ruff(tmp_path):
    write(tmp_path, "pyproject.toml", PYPROJECT + "[tool.ruff]\nline-length = 100\n")
    steps = gates.plan_check(tmp_path, which=lambda n: n)
    assert [s[0] for s in steps] == ["formato", "lint", "tests"]
    assert steps[0][1][:3] == ["ruff", "format", "--check"]
    assert steps[2][1][-2:] == ["-m", "fast"]


def test_plan_check_skips_missing_tools_and_unconfigured_ruff(tmp_path):
    write(tmp_path, "pyproject.toml", PYPROJECT + "[tool.ruff]\n")
    assert [s[0] for s in gates.plan_check(tmp_path, which=lambda n: None)] == ["tests"]
    write(tmp_path, "pyproject.toml", PYPROJECT)
    assert [s[0] for s in gates.plan_check(tmp_path, which=lambda n: n)] == ["tests"]


def test_plan_check_without_fast_marker_runs_all(tmp_path):
    write(tmp_path, "pyproject.toml", "[project]\nname='x'\n")
    argv = gates.plan_check(tmp_path, which=lambda n: None)[0][1]
    assert "fast" not in argv


def test_plan_check_rust(tmp_path):
    write(tmp_path, "Cargo.toml", "[package]\nname='x'\n")
    steps = gates.plan_check(tmp_path, which=lambda n: n)
    assert [s[1][:2] for s in steps] == [["cargo", "fmt"], ["cargo", "clippy"], ["cargo", "test"]]
    assert gates.plan_check(tmp_path, which=lambda n: None) == []


def test_plan_check_empty_project(tmp_path):
    assert gates.plan_check(tmp_path) == []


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
