import csv
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from mas.runner import BudgetExceeded, Runner, RunnerError, RunnerNetworkError, RunnerTimeout, parse_reset

FAKE = Path(__file__).parent / "fake_claude.py"


@pytest.fixture
def env(tmp_path, monkeypatch):
    (tmp_path / "plugin" / "roles").mkdir(parents=True)
    (tmp_path / "plugin" / "roles" / "implementer.md").write_text(
        "ROL: implementador", encoding="utf-8")
    (tmp_path / "target").mkdir()
    log = tmp_path / "log.jsonl"
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
    monkeypatch.setenv("FAKE_CLAUDE_SCENARIO", str(tmp_path / "scenario.json"))
    cfg = {
        "paths": {"target": str(tmp_path / "target"), "ledger": "ledger.csv", "plugin": "plugin"},
        "models": {"implementer": "sonnet"},
        "budgets": {"step_usd": 5.0, "max_turns": 40},
        "runner": {"timeout_s": 30, "limit_margin_s": 60, "limit_fallback_s": 1800,
                   "max_limit_waits": 3},
        "tools": {"implementer": ["Read", "Edit", "Bash(git diff:*)"]},
    }
    sleeps, now = [], datetime(2026, 12, 4, 10, 0, 0)

    def scenario(*steps):
        (tmp_path / "scenario.json").write_text(json.dumps(steps), encoding="utf-8")

    def make(**kw):
        return Runner(cfg, tmp_path, claude_cmd=[sys.executable, str(FAKE)],
                      sleep=sleeps.append, now=lambda: now, **kw)

    def calls():
        lines = log.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines]

    def ledger():
        with open(tmp_path / "ledger.csv", encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))

    return SimpleNamespace(scenario=scenario, make=make, calls=calls, ledger=ledger,
                           sleeps=sleeps, now=now, cfg=cfg, root=tmp_path)


def test_success_builds_command_and_prompt(env):
    env.scenario({"mode": "ok", "cost": 0.4, "text": "listo"})
    r = env.make().run("implementer", "FICHA F1-1", step="F1-1")
    assert (r.ok, r.text, r.cost, r.turns) == (True, "listo", 0.4, 3)
    call = env.calls()[0]
    a = call["argv"]
    assert a[a.index("--model") + 1] == "sonnet"
    assert a[a.index("--max-turns") + 1] == "40"
    assert a[a.index("--output-format") + 1] == "json"
    assert a[a.index("--plugin-dir") + 1] == str(env.root / "plugin")
    assert a[a.index("--settings") + 1] == str(env.root / "plugin" / "settings.json")
    assert a[a.index("--allowedTools") + 1] == "Read,Edit,Bash(git diff:*)"
    assert a[a.index("--max-budget-usd") + 1] == "5.0"
    assert "--strict-mcp-config" in a and "-p" in a
    assert call["stdin"] == "ROL: implementador\n\nFICHA F1-1"


def test_session_gets_role_and_step_in_environment(env):
    env.scenario({"mode": "ok"})
    env.make().run("implementer", "x", step="F1-1")
    assert env.calls()[0]["env"] == {"MAS_ROLE": "implementer", "MAS_STEP": "F1-1"}


def test_success_writes_ledger(env):
    env.scenario({"mode": "ok", "cost": 0.4})
    env.make().run("implementer", "x", step="F1-1")
    env.make().run("implementer", "x", step="F1-1")
    rows = env.ledger()
    assert len(rows) == 2  # una sola cabecera
    row = rows[0]
    assert (row["step"], row["role"], row["model"], row["outcome"]) == (
        "F1-1", "implementer", "sonnet", "ok")
    assert (row["input_tokens"], row["output_tokens"]) == ("100", "50")
    assert (row["cache_read_tokens"], row["cache_creation_tokens"]) == ("7", "3")
    assert float(row["cost_usd"]) == 0.4


def test_timeout(env):
    env.scenario({"mode": "sleep", "seconds": 30})
    with pytest.raises(RunnerTimeout):
        env.make().run("implementer", "x", step="F1-1", timeout_s=1)
    assert env.ledger()[0]["outcome"] == "timeout"


def test_usage_limit_waits_until_reset_then_retries(env):
    reset = env.now + timedelta(hours=2)
    env.scenario({"mode": "limit", "reset": f"|{int(reset.timestamp())}"},
                 {"mode": "ok", "text": "tras la espera"})
    r = env.make().run("implementer", "x", step="F1-1")
    assert r.text == "tras la espera"
    assert len(env.calls()) == 2
    assert env.sleeps == [pytest.approx(2 * 3600 + 60)]
    assert [x["outcome"] for x in env.ledger()] == ["usage_limit", "ok"]


def test_usage_limit_without_reset_uses_fallback(env):
    env.scenario({"mode": "limit"}, {"mode": "ok"})
    env.make().run("implementer", "x", step="F1-1")
    assert env.sleeps == [1800]


def test_usage_limit_gives_up_after_max_waits(env):
    env.scenario({"mode": "limit"})
    with pytest.raises(RunnerError, match="límite de uso"):
        env.make().run("implementer", "x", step="F1-1")
    assert len(env.calls()) == 4 and len(env.sleeps) == 3


def test_on_wait_callback(env):
    env.scenario({"mode": "limit"}, {"mode": "ok"})
    seen = []
    env.make(on_wait=lambda role, until: seen.append((role, until))).run(
        "implementer", "x", step="F1-1")
    assert seen == [("implementer", env.now + timedelta(seconds=1800))]


def test_budget_exceeded_by_cost(env):
    env.scenario({"mode": "ok", "cost": 6.0})
    with pytest.raises(BudgetExceeded) as ei:
        env.make().run("implementer", "x", step="F1-1")
    assert ei.value.cost == 6.0
    assert env.ledger()[0]["outcome"] == "budget"  # se registra aunque falle


def test_budget_exceeded_reported_by_claude(env):
    env.scenario({"mode": "error", "subtype": "error_max_budget_usd", "cost": 1.0})
    with pytest.raises(BudgetExceeded):
        env.make().run("implementer", "x", step="F1-1", budget_usd=1.0)


def test_budget_override_is_passed(env):
    env.scenario({"mode": "ok", "cost": 0.1})
    env.make().run("implementer", "x", step="F1-1", budget_usd=2.5)
    a = env.calls()[0]["argv"]
    assert a[a.index("--max-budget-usd") + 1] == "2.5"


def test_max_turns_is_not_ok(env):
    env.scenario({"mode": "error", "subtype": "error_max_turns"})
    r = env.make().run("implementer", "x", step="F1-1")
    assert not r.ok and r.subtype == "error_max_turns"
    assert env.ledger()[0]["outcome"] == "error_max_turns"


def test_garbage_output_is_error(env):
    env.scenario({"mode": "garbage"})
    with pytest.raises(RunnerError, match="JSON"):
        env.make().run("implementer", "x", step="F1-1")


def test_network_failure_is_a_retryable_error_and_is_logged(env):
    env.scenario({"mode": "network"})
    with pytest.raises(RunnerNetworkError):
        env.make().run("implementer", "x", step="F1-1")
    assert env.ledger()[0]["outcome"] == "network"


def test_network_error_inside_json_result_is_also_network(env):
    env.scenario({"mode": "error", "text": "API Error: fetch failed (ETIMEDOUT)"})
    with pytest.raises(RunnerNetworkError):
        env.make().run("implementer", "x", step="F1-1")


def test_timeout_and_network_errors_are_runner_errors():
    assert issubclass(RunnerTimeout, RunnerError) and issubclass(RunnerNetworkError, RunnerError)


def test_unknown_role_and_missing_prompt(env):
    env.scenario({"mode": "ok"})
    with pytest.raises(ValueError):
        env.make().run("fontanero", "x", step="F1-1")
    env.cfg["models"]["reviewer"] = "opus"
    env.cfg["tools"]["reviewer"] = ["Read"]
    with pytest.raises(FileNotFoundError):
        env.make().run("reviewer", "x", step="F1-1")


def test_parse_reset():
    now = datetime(2026, 12, 4, 10, 0, 0)
    assert parse_reset("limit reached|1800000000", now) == datetime.fromtimestamp(1800000000)
    assert parse_reset("5-hour limit reached - resets 3pm", now) == datetime(2026, 12, 4, 15, 0)
    # ya pasó hoy: mañana
    assert parse_reset("limit reached - resets 9:30am", now) == datetime(2026, 12, 5, 9, 30)
    assert parse_reset("sin hora", now) is None


def test_limit_text_in_successful_answer_does_not_wait(env):
    """El detector solo mira errores de claude, nunca el texto de una respuesta correcta."""
    env.scenario({"mode": "ok", "text": "Claude AI usage limit reached, resets 3pm"})
    r = env.make().run("implementer", "x", step="F1-1")
    assert r.ok and env.sleeps == [] and len(env.calls()) == 1
    assert env.ledger()[0]["outcome"] == "ok"


def test_limit_text_with_exit_zero_and_no_json_does_not_wait(env, monkeypatch):
    """Salida sin JSON y código 0 que menciona el límite: es un error, no una espera."""
    env.scenario({"mode": "garbage"})
    monkeypatch.setattr("mas.runner._LIMIT_RE", __import__("re").compile("esto no"))
    with pytest.raises(RunnerError, match="JSON"):
        env.make().run("implementer", "x", step="F1-1")
    assert env.sleeps == []


def test_real_output_fixture_is_parsed(env):
    """tests/fixtures/claude_ok.json es salida real de `claude -p --output-format json`."""
    env.scenario({"mode": "fixture"})
    r = env.make().run("implementer", "x", step="F1-1")
    assert r.ok and r.subtype == "success" and r.turns == 1
    assert r.cost == pytest.approx(0.00125086)
    row = env.ledger()[0]
    assert (row["input_tokens"], row["output_tokens"]) == ("2", "307")
    assert row["cache_read_tokens"] == "17541" and row["cache_creation_tokens"] == "7374"


def test_fake_has_the_fields_the_runner_reads_in_real_output(tmp_path):
    real = json.loads((FAKE.parent / "fixtures" / "claude_ok.json").read_text(encoding="utf-8"))
    import subprocess, os
    scen = tmp_path / "scenario.json"
    scen.write_text(json.dumps([{"mode": "ok"}]), encoding="utf-8")
    fake = json.loads(subprocess.run(
        [sys.executable, str(FAKE)], capture_output=True, text=True, encoding="utf-8",
        input="", env={**os.environ, "FAKE_CLAUDE_SCENARIO": str(scen)},
    ).stdout)
    assert set(fake) <= set(real)
    assert set(fake["usage"]) <= set(real["usage"])


def test_fake_counter_lives_next_to_the_scenario_not_in_fixtures(tmp_path):
    """tests/fixtures/ solo tiene ficheros estáticos: el contador del falso va con el guion."""
    import subprocess, os
    scen = tmp_path / "scenario.json"
    scen.write_text(json.dumps([{"mode": "ok"}]), encoding="utf-8")
    subprocess.run([sys.executable, str(FAKE)], capture_output=True, text=True, encoding="utf-8",
                   input="", env={**os.environ, "FAKE_CLAUDE_SCENARIO": str(scen)}, check=True)
    assert (tmp_path / "scenario.n").exists()
    assert [p.name for p in (FAKE.parent / "fixtures").iterdir()] == ["claude_ok.json"]


# ---------- crédito de la API primero, suscripción después ----------

KEY = "sk-ant-api03-SECRETA-no-debe-salir"
LOW = "Credit balance is too low"


@pytest.fixture
def credit(env, monkeypatch):
    from mas.state import State
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    st = State(env.root / "state.db")
    notes = []

    def make(api_key=KEY, **kw):
        return env.make(api_key=api_key, credit=st, on_notice=notes.append, **kw)

    yield SimpleNamespace(make=make, st=st, notes=notes)
    st.close()


def keys(env):
    return [c["api_key"] for c in env.calls()]


def test_api_key_goes_only_to_the_claude_process(env, credit):
    import os
    env.scenario({"mode": "ok"})
    credit.make().run("implementer", "x", step="F1-1")
    assert keys(env) == [KEY]
    assert "ANTHROPIC_API_KEY" not in os.environ  # nunca al entorno global
    assert env.ledger()[0]["paid_with"] == "api"


def test_without_a_mas_key_nothing_changes_and_it_is_paid_by_subscription(env, credit):
    env.scenario({"mode": "ok"})
    credit.make(api_key=None).run("implementer", "x", step="F1-1")
    assert keys(env) == [None]
    assert env.ledger()[0]["paid_with"] == "subscription"
    assert credit.notes == []


def test_exhausted_credit_relaunches_the_same_session_with_the_subscription(env, credit, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "clave-global-ajena")  # tampoco debe colarse en la 2.ª
    env.scenario({"mode": "credit_if_key"})
    r = env.make(api_key=KEY, credit=credit.st, on_notice=credit.notes.append).run(
        "implementer", "FICHA", step="F1-1")
    assert r.ok
    assert keys(env) == [KEY, None]
    assert env.calls()[0]["stdin"] == env.calls()[1]["stdin"]  # la misma sesión
    assert credit.st.credit_exhausted() is True
    assert credit.notes == ["Créditos de API agotados; sigo con la suscripción"]
    assert [(x["outcome"], x["paid_with"]) for x in env.ledger()] == [
        ("credit_exhausted", "api"), ("ok", "subscription")]
    assert env.sleeps == []  # sin esperas ni intervención


@pytest.mark.parametrize("mode", ["credit", "credit_stderr"])
def test_credit_error_detected_in_json_result_or_in_stderr(env, credit, mode):
    env.scenario({"mode": mode}, {"mode": "ok"})
    assert credit.make().run("implementer", "x", step="F1-1").ok
    assert keys(env) == [KEY, None] and credit.st.credit_exhausted()


def test_credit_patterns_are_configurable(env, credit):
    env.cfg["credit"] = {"exhausted_patterns": ["monedero vacío"]}
    env.scenario({"mode": "credit", "text": "Error: monedero vacío"}, {"mode": "ok"})
    assert credit.make().run("implementer", "x", step="F1-1").ok
    assert keys(env) == [KEY, None]
    env.cfg["credit"] = {"exhausted_patterns": ["otra cosa"]}
    credit.st.set_credit_exhausted(False)
    env.scenario({"mode": "credit"})
    r = credit.make().run("implementer", "x", step="F1-2")
    assert r.ok is False and credit.st.credit_exhausted() is False  # ya no se reconoce como saldo


def test_after_exhaustion_the_key_is_not_used_again_until_credit_on(env, credit):
    env.scenario({"mode": "credit_if_key"})
    credit.make().run("implementer", "x", step="F1-1")
    credit.make().run("implementer", "x", step="F1-2")  # otro Runner: el estado está en SQLite
    assert keys(env) == [KEY, None, None]
    assert len(credit.notes) == 1
    credit.st.set_credit_exhausted(False)  # /credit on
    credit.make().run("implementer", "x", step="F1-3")
    assert keys(env)[3] == KEY  # reactivada: la clave vuelve a ser la primera opción
    assert env.ledger()[3]["paid_with"] == "api"


def test_exhausted_state_survives_reopening_the_database(env, credit):
    from mas.state import State
    credit.st.set_credit_exhausted(True)
    with State(env.root / "state.db") as other:
        assert other.credit_exhausted() is True


def test_key_never_appears_in_errors_or_ledger(env, credit):
    env.scenario({"mode": "leak"})
    with pytest.raises(RunnerError) as e:
        credit.make().run("implementer", "x", step="F1-1")
    assert KEY not in str(e.value)
    assert KEY not in (env.root / "ledger.csv").read_text(encoding="utf-8")


def test_old_ledger_gets_the_paid_with_column(env, credit):
    from mas.runner import LEDGER_FIELDS
    old = LEDGER_FIELDS[:-1]
    (env.root / "ledger.csv").write_text(",".join(old) + "\n" + ",".join(["1"] * len(old)) + "\n",
                                         encoding="utf-8")
    env.scenario({"mode": "ok"})
    credit.make().run("implementer", "x", step="F1-1")
    rows = env.ledger()
    assert [r["paid_with"] for r in rows] == ["", "api"] and rows[0]["step"] == "1"


def test_session_gets_the_runs_folder_from_config(env):
    """El hook protect.py lee MAS_RUNS: la carpeta de `paths.runs` no puede estar fija en el hook."""
    env.cfg["paths"]["runs"] = "runs-ensayo"
    env.scenario({"mode": "ok"})
    env.make().run("implementer", "x", step="F1-1")
    assert env.calls()[0]["runs"] == str(env.root / "runs-ensayo")


def test_allow_protected_paths_go_to_the_session_environment_only_when_given(env):
    env.scenario({"mode": "ok"})
    env.make().run("implementer", "x", step="F1-1")
    env.make().run("implementer", "x", step="F1-1", allow_protected=["data/", ".github/workflows/"])
    assert [c["allow"] for c in env.calls()] == [None, "data/,.github/workflows/"]
