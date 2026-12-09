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


@pytest.fixture
def venv(tmp_path):
    """site-packages falso: `installed.txt` dice qué paquetes hay instalados."""
    site = tmp_path / "venv" / "site-packages"
    site.mkdir(parents=True)
    (site / "installed.txt").write_text("", encoding="utf-8")
    return site


def install(site, *names):
    (site / "installed.txt").write_text("\n".join(names), encoding="utf-8")


def fake_audit(site, seen=None, fail_times=0):
    """pip-audit falso: audita el entorno instalado (`--path`), no resuelve nada; cargo-audit falso por Cargo.lock."""
    calls = {"n": 0}

    def run(argv, cwd, timeout=0, shell=False):
        if argv[0] == "git":
            return security.gates.run_cmd(argv, cwd, timeout)
        if argv[0] == "PY":
            return 0, str(site)
        if argv[0] == "pip-audit":
            calls["n"] += 1
            assert "-r" not in argv and argv[argv.index("--path") + 1] == str(site)
            if seen is not None:
                seen.append(argv)
            if calls["n"] <= fail_times:
                return 1, "ERROR:pip_audit._virtual_env:internal pip failure: ResolutionImpossible"
            pkgs = (site / "installed.txt").read_text(encoding="utf-8").split()
            vulns = [(n, f"PYSEC-{n}") for n in pkgs if n in ("viejo", "nuevo")]
            Path(argv[argv.index("-o") + 1]).write_text(pip_json(*vulns), encoding="utf-8")
            return (1 if vulns else 0), ""
        lock = Path(argv[argv.index("-f") + 1]).read_text(encoding="utf-8")
        vulns = [{"advisory": {"id": "RUSTSEC-1"}, "package": {"name": "crate"}}] if "crate" in lock else []
        return (1 if vulns else 0), json.dumps({"vulnerabilities": {"list": vulns}})
    run.calls = calls
    return run


def pyproject(*deps):
    return (f'[project]\nname = "p"\ndependencies = {json.dumps(list(deps))}\n'
            '[project.optional-dependencies]\ndev = ["p[x]", "pytest"]\n')


def commit(repo):
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "chore: deps")


def gate(repo, run, baseline, **kw):
    return security.audit_gate(repo, "main", ALL, run=run, which=found, python="PY", baseline=baseline, **kw)


def test_audit_checks_the_installed_env_and_only_new_findings_block(repo, venv, tmp_path):
    write(repo, "pyproject.toml", pyproject("viejo", "nuevo"))
    base = tmp_path / "b" / "pip-audit.json"
    install(venv, "viejo")
    run = fake_audit(venv)
    assert security.refresh_baseline(repo, ALL, base, python="PY", run=run, which=found) == ""
    install(venv, "viejo", "nuevo")
    g = gate(repo, run, base)
    assert not g.ok and "PYSEC-nuevo" in g.output and "PYSEC-viejo" not in g.output
    assert "viejo" in "".join(g.warnings) and not g.fault
    install(venv, "viejo")
    g = gate(repo, run, base)
    assert g.ok and "PYSEC-viejo" in "".join(g.warnings)


def test_audit_never_re_resolves_pyproject(repo, venv, tmp_path):
    write(repo, "pyproject.toml", pyproject("jsonschema==4.26.0"))
    seen = []
    base = tmp_path / "b.json"
    base.write_text(json.dumps({"vulns": []}), encoding="utf-8")
    assert gate(repo, fake_audit(venv, seen), base).ok
    assert len(seen) == 1 and "-r" not in seen[0]


def test_audit_without_baseline_takes_the_current_env_and_says_so(repo, venv, tmp_path):
    write(repo, "requirements.txt", "viejo\n")
    install(venv, "viejo")
    base = tmp_path / "runs" / "_baseline" / "pip-audit.json"
    g = gate(repo, fake_audit(venv), base)
    assert g.ok and "sin línea base" in g.output and base.is_file()
    assert json.loads(base.read_text(encoding="utf-8"))["vulns"] == ["viejo: PYSEC-viejo"]


def test_audit_retries_once_an_internal_tool_failure(repo, venv, tmp_path):
    write(repo, "requirements.txt", "x\n")
    base = tmp_path / "b.json"
    base.write_text(json.dumps({"vulns": []}), encoding="utf-8")
    run = fake_audit(venv, fail_times=1)
    assert gate(repo, run, base).ok and run.calls["n"] == 2


def test_audit_persistent_internal_failure_is_not_a_vulnerability(repo, venv, tmp_path):
    write(repo, "requirements.txt", "x\n")
    base = tmp_path / "b.json"
    base.write_text(json.dumps({"vulns": []}), encoding="utf-8")
    run = fake_audit(venv, fail_times=9)
    g = gate(repo, run, base)
    assert not g.ok and g.fault == "tool" and run.calls["n"] == 2
    assert "no es una vulnerabilidad" in g.output and "ResolutionImpossible" in g.output


def test_refresh_baseline_reports_failure_and_writes_nothing(repo, venv, tmp_path):
    write(repo, "requirements.txt", "x\n")
    base = tmp_path / "b" / "pip-audit.json"
    why = security.refresh_baseline(repo, ALL, base, python="PY", run=fake_audit(venv, fail_times=9), which=found)
    assert "no es una vulnerabilidad" in why and not base.exists()
    assert security.refresh_baseline(repo, {**ALL, "pip_audit": False}, base, python="PY",
                                     run=fake_audit(venv), which=found) == ""
    assert not base.exists()


def test_audit_cargo_lock_still_compares_against_main(repo, venv, tmp_path):
    write(repo, "engine/Cargo.lock", "crate\n")
    g = gate(repo, fake_audit(venv), tmp_path / "b.json")
    assert not g.ok and "RUSTSEC-1" in g.output
    off = {**ALL, "cargo_audit": False}
    assert security.audit_gate(repo, "main", off, run=fake_audit(venv), which=found, python="PY",
                               baseline=tmp_path / "b.json").skipped


def test_audit_fails_closed(repo, venv, tmp_path):
    write(repo, "requirements.txt", "nuevo\n")
    g = security.audit_gate(repo, "main", ALL, which=lambda t: None, python="PY", baseline=tmp_path / "b.json")
    assert not g.ok and g.fault == "tool" and "pip-audit" in g.output

    def broken(argv, cwd, timeout=0, shell=False):
        if argv[0] == "git":
            return security.gates.run_cmd(argv, cwd, timeout)
        if argv[0] == "PY":
            return 0, str(venv)
        return 1, "sin red"
    g = gate(repo, broken, tmp_path / "b.json")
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
