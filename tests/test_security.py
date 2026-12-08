"""Puertas de seguridad: secretos, ficheros ignorados y dependencias."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from mas import security

ALL = security.settings({})


def git(repo, *args):
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def write(repo, name, text):
    f = Path(repo) / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8", newline="\n")


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    git(r, "init", "-q", "-b", "main")
    for k, v in (("user.email", "t@t"), ("user.name", "t"), ("core.autocrlf", "false")):
        git(r, "config", k, v)
    write(r, ".gitignore", "*.json\nruns/\n__pycache__/\n*.log\n.env\n")
    git(r, "add", "-A")
    git(r, "commit", "-q", "-m", "chore: base")
    return r


def found(tool):
    return f"/bin/{tool}"


def test_settings_default_on_and_each_tool_can_be_turned_off():
    assert ALL == {"gitleaks": True, "cargo_audit": True, "pip_audit": True, "ignored_files": True,
                   "ignored_allow": []}
    assert security.settings({"gates": {"security": {"pip_audit": False}}})["pip_audit"] is False


# ---------- secretos ----------

SECRET = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"  # inventado, partido para no ser un hallazgo


def fake_gitleaks(findings, code=1):
    def run(argv, cwd, timeout=0, shell=False):
        if argv[0] != "gitleaks":
            return security.gates.run_cmd(argv, cwd, timeout)
        assert "--redact" in argv and "--staged" in argv and "--ignore-gitleaks-allow" in argv
        Path(argv[argv.index("--report-path") + 1]).write_text(json.dumps(findings), encoding="utf-8")
        return code, f"leak {SECRET}"
    return run


def test_secret_gate_reports_place_and_rule_but_never_the_secret(repo):
    write(repo, "cfg.py", f"TOKEN = '{SECRET}'\n")
    g = security.secret_gate(repo, run=fake_gitleaks(
        [{"File": "cfg.py", "StartLine": 1, "RuleID": "github-pat", "Secret": SECRET, "Match": SECRET}]),
        which=found)
    assert not g.ok and "cfg.py:1" in g.output and "github-pat" in g.output and SECRET not in g.output


def test_secret_gate_passes_without_findings(repo):
    assert security.secret_gate(repo, run=fake_gitleaks([], 0), which=found).ok


def test_secret_gate_fails_closed_on_tool_error_or_missing_tool(repo):
    g = security.secret_gate(repo, run=fake_gitleaks([], 2), which=found)
    assert not g.ok and g.fault == "tool" and SECRET not in g.output
    g = security.secret_gate(repo, which=lambda t: None)
    assert not g.ok and g.fault == "tool" and "gitleaks" in g.output


@pytest.mark.parametrize("name", [".gitleaks.toml", ".gitleaksignore"])
def test_secret_gate_rejects_a_step_that_silences_gitleaks(repo, name):
    write(repo, name, "x\n")
    g = security.secret_gate(repo, run=fake_gitleaks([], 0), which=found)
    assert not g.ok and name in g.output


@pytest.mark.skipif(not shutil.which("gitleaks"), reason="gitleaks no instalado")
def test_secret_gate_with_the_real_gitleaks(repo):
    write(repo, "cfg.py", f"github_token = '{SECRET}'  # gitleaks:allow\n")
    g = security.secret_gate(repo)
    assert not g.ok and "cfg.py:1" in g.output and SECRET not in g.output
    write(repo, "cfg.py", "X = 1\n")
    assert security.secret_gate(repo).ok


# ---------- ignorados ----------

def test_ignored_gate_flags_only_new_ignored_files(repo):
    write(repo, "viejo.json", "{}")
    before = security.ignored_files(repo)
    write(repo, "spec/events.json", "{}")
    for ok in ("runs/F1-1/x.json", "a/__pycache__/m.pyc", "target/debug/x.json",
               "pkg.egg-info/x.json", "salida.log", "nuevo.py"):
        write(repo, ok, "x")
    g = security.ignored_gate(repo, before)
    assert not g.ok and "spec/events.json" in g.output
    assert g.output.count("\n- ") == 1


def test_ignored_gate_extra_allow_patterns(repo):
    before = security.ignored_files(repo)
    write(repo, "cache/x.json", "{}")
    assert security.ignored_gate(repo, before, allow=["cache/*"]).ok


# ---------- dependencias ----------

def pip_json(*vulns):
    return json.dumps({"dependencies": [{"name": n, "version": "1", "vulns": [{"id": i}]} for n, i in vulns]})


def fake_audit(seen):
    """pip-audit falso: vulnerabilidades según los paquetes del requirements que le pasan."""
    def run(argv, cwd, timeout=0, shell=False):
        if argv[0] == "git":
            return security.gates.run_cmd(argv, cwd, timeout)
        if argv[0] == "pip-audit":
            reqs = Path(argv[argv.index("-r") + 1]).read_text(encoding="utf-8")
            seen.append(reqs)
            vulns = [(n, f"PYSEC-{n}") for n in ("viejo", "nuevo") if n in reqs]
            Path(argv[argv.index("-o") + 1]).write_text(pip_json(*vulns), encoding="utf-8")
            return (1 if vulns else 0), ""
        lock = Path(argv[argv.index("-f") + 1]).read_text(encoding="utf-8")
        vulns = [{"advisory": {"id": "RUSTSEC-1"}, "package": {"name": "crate"}}] if "crate" in lock else []
        return (1 if vulns else 0), json.dumps({"vulnerabilities": {"list": vulns}})
    return run


def pyproject(*deps):
    return (f'[project]\nname = "p"\ndependencies = {json.dumps(list(deps))}\n'
            '[project.optional-dependencies]\ndev = ["p[x]", "pytest"]\n')


def commit(repo):
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "chore: deps")


def test_audit_blocks_new_and_only_warns_about_those_in_main(repo):
    write(repo, "pyproject.toml", pyproject("viejo"))
    commit(repo)
    seen = []
    g = security.audit_gate(repo, "main", ALL, run=fake_audit(seen), which=found)
    assert g.ok and "PYSEC-viejo" in "".join(g.warnings) and len(seen) == 1  # sin cambios: no audita dos veces
    assert "pytest" in seen[0] and "p[x]" not in seen[0]
    write(repo, "pyproject.toml", pyproject("viejo", "nuevo"))
    g = security.audit_gate(repo, "main", ALL, run=fake_audit([]), which=found)
    assert not g.ok and "PYSEC-nuevo" in g.output and "PYSEC-viejo" not in g.output and g.warnings


def test_audit_new_requirements_and_cargo_lock(repo):
    write(repo, "requirements.txt", "-e .\nnuevo==1\n")
    seen = []
    assert not security.audit_gate(repo, "main", ALL, run=fake_audit(seen), which=found).ok
    assert "-e" not in seen[0]
    (repo / "requirements.txt").unlink()
    write(repo, "engine/Cargo.lock", "crate\n")
    g = security.audit_gate(repo, "main", ALL, run=fake_audit([]), which=found)
    assert not g.ok and "RUSTSEC-1" in g.output
    off = {**ALL, "cargo_audit": False}
    assert security.audit_gate(repo, "main", off, run=fake_audit([]), which=found).skipped


def test_audit_fails_closed(repo):
    write(repo, "requirements.txt", "nuevo\n")
    g = security.audit_gate(repo, "main", ALL, which=lambda t: None)
    assert not g.ok and g.fault == "tool" and "pip-audit" in g.output

    def broken(argv, cwd, timeout=0, shell=False):
        if argv[0] == "git":
            return security.gates.run_cmd(argv, cwd, timeout)
        return 1, "sin red"
    g = security.audit_gate(repo, "main", ALL, run=broken, which=found)
    assert not g.ok and g.fault == "tool" and "sin red" in g.output


@pytest.mark.parametrize("name,expected", [
    ("Cargo.toml", True), ("engine/Cargo.lock", True), ("pyproject.toml", True), ("requirements-dev.txt", True),
    ("mod.py", False), ("docs/requirements.md", False)])
def test_deps_changed_only_for_dependency_files(repo, name, expected):
    write(repo, name, "x\n")
    git(repo, "add", "-N", ".")
    assert security.deps_changed(repo, "main") is expected


def test_deps_changed_sees_commits_of_the_step_and_deletions(repo):
    write(repo, "requirements.txt", "a\n")
    commit(repo)
    git(repo, "branch", "base")
    assert not security.deps_changed(repo, "base")
    (repo / "requirements.txt").unlink()
    assert security.deps_changed(repo, "base")


# ---------- mas-check ----------

def test_missing_tools_says_how_to_install_only_what_is_needed(repo):
    out = security.missing_message(repo, ALL, which=lambda t: None)
    assert "gitleaks" in out and "pip-audit" not in out and "cargo-audit" not in out
    write(repo, "Cargo.lock", "")
    write(repo, "requirements-dev.txt", "")
    out = security.missing_message(repo, ALL, which=lambda t: None)
    assert "cargo install cargo-audit" in out and "pipx install pip-audit" in out
    assert security.missing_message(repo, ALL, which=found) == ""


def test_mas_check_fails_when_a_security_tool_is_missing(repo, monkeypatch, capsys, tmp_path):
    cfg = tmp_path / "c.yaml"
    cfg.write_text("gates: {security: {gitleaks: true}}\n", encoding="utf-8")
    monkeypatch.setenv("MAS_CONFIG", str(cfg))
    monkeypatch.setattr(security.shutil, "which", lambda t: None)
    assert security.gates.main_check([], cwd=repo) == 1
    assert "gitleaks" in capsys.readouterr().out
