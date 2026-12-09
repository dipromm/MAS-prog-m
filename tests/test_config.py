"""El config.yaml real tiene todas las claves que el código espera (p. ej. nada quedó dentro de un comentario)."""
import pytest
import yaml

from mas.cli import ROOT

EXPECTED = {
    "paths": ["root", "target", "target_venv", "db", "env", "runs", "ledger", "plugin", "lessons", "protected"],
    "models": ["planner", "reviewer", "implementer", "summarizer", "plan-reviewer"],
    "budgets": ["step_usd", "phase_usd", "max_turns", "max_attempts"],
    "telegram": ["poll_interval_s", "long_poll_s", "lock_lease_s", "api_base"],
    "runner": ["claude", "timeout_s", "limit_margin_s", "limit_fallback_s", "max_limit_waits"],
    "tools": ["planner", "implementer", "reviewer", "summarizer", "plan-reviewer"],
    "loop": ["max_fixes", "extra_fixes", "max_ci_failures", "merge_poll_s"],
    "questions": ["default_after_min"],
    "summary": ["at"],
    "git": ["remote", "main"],
    "ci": ["enabled", "per_step", "poll_s", "appear_timeout_s"],
    "gates": ["timeout_s", "security"],
    "credit": ["exhausted_patterns"],
}


@pytest.fixture(scope="module")
def cfg():
    return yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))


def test_channel_is_a_known_one(cfg):
    assert cfg["channel"] in ("console", "telegram")


@pytest.mark.parametrize("section", EXPECTED)
def test_section_has_every_expected_key(cfg, section):
    assert isinstance(cfg.get(section), dict), f"falta la sección {section}"
    missing = [k for k in EXPECTED[section] if k not in cfg[section]]
    assert not missing, f"faltan en {section}: {missing}"


def test_no_unexpected_sections(cfg):
    assert set(cfg) == set(EXPECTED) | {"channel"}


def test_values_have_the_right_type(cfg):
    assert cfg["telegram"]["api_base"].startswith("https://")
    for k in ("poll_interval_s", "long_poll_s", "lock_lease_s"):
        assert isinstance(cfg["telegram"][k], int) and cfg["telegram"][k] > 0
    assert cfg["questions"]["default_after_min"] == 30 and cfg["summary"]["at"] == "21:00"
    assert cfg["loop"]["extra_fixes"] == 2
    assert isinstance(cfg["credit"]["exhausted_patterns"], list) and cfg["credit"]["exhausted_patterns"]
    assert isinstance(cfg["ci"]["enabled"], bool)
    assert all(isinstance(v, list) and v for v in cfg["tools"].values())


def test_security_has_one_switch_per_tool(cfg):
    assert {"gitleaks", "cargo_audit", "pip_audit", "ignored_files"} <= set(cfg["gates"]["security"])


def test_ensayo_config_has_the_same_keys_and_is_isolated_from_the_real_one(cfg):
    ens = yaml.safe_load((ROOT / "config.ensayo.yaml").read_text(encoding="utf-8"))
    assert {s: set(v) for s, v in ens.items() if isinstance(v, dict)} == \
        {s: set(v) for s, v in cfg.items() if isinstance(v, dict)}
    assert ens["paths"]["target"] == "~/magic-ensayo" and ens["ci"]["enabled"] is False
    assert ens["budgets"]["step_usd"] == 3.0
    for k in ("db", "runs", "ledger", "lessons"):  # el ensayo no mezcla estado ni ledger con los reales
        assert ens["paths"][k] != cfg["paths"][k]
    assert ens["git"]["remote"] != "origin"  # no empuja a GitHub


def test_sandbox_config_has_the_same_keys_and_never_targets_magic(cfg):
    sb = yaml.safe_load((ROOT / "config.sandbox.yaml").read_text(encoding="utf-8"))
    assert {s: set(v) for s, v in sb.items() if isinstance(v, dict)} == \
        {s: set(v) for s, v in cfg.items() if isinstance(v, dict)}
    assert "sandbox" in sb["paths"]["target"].lower() and "magic" not in sb["paths"]["target"].lower()
    assert sb["ci"]["enabled"] is True and sb["git"]["remote"] == "origin"
    for k in ("db", "runs", "ledger"):
        assert sb["paths"][k] != cfg["paths"][k]


def test_real_config_targets_the_real_repo_with_its_own_venv_and_ci(cfg):
    assert cfg["paths"]["target"] == "~/magic" and cfg["paths"]["target_venv"] == "~/magic/.venv"
    assert cfg["ci"]["enabled"] is True
    assert "ensayo" not in str(cfg["paths"]) and "sandbox" not in str(cfg["paths"])
    assert cfg["git"]["remote"] == "origin" and cfg["git"]["main"] == "main"


def test_ci_per_step_defaults_to_false_in_every_config():
    for name in ("config.yaml", "config.ensayo.yaml", "config.sandbox.yaml"):
        c = yaml.safe_load((ROOT / name).read_text(encoding="utf-8"))
        assert c["ci"]["per_step"] is False, name


def test_runner_timeout_only_cuts_really_hung_sessions(cfg):
    # claude -p con --output-format json no emite nada hasta el final: no hay corte por inactividad posible,
    # así que el tope por sesión es de una hora y se reintenta sin contar intento
    assert cfg["runner"]["timeout_s"] == 3600
