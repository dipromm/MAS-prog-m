"""Textos de /status, /budget y /log (solo lectura)."""
import csv
from datetime import datetime

import pytest

from mas import report
from mas.state import State

NOW = datetime(2026, 12, 4, 15, 30, 0)
CFG = {"paths": {"runs": "runs", "ledger": "ledger.csv"}, "budgets": {"step_usd": 5.0, "phase_usd": 50.0}}


@pytest.fixture
def st(tmp_path):
    with State(tmp_path / "s.db") as s:
        for i in ("F1-1", "F1-2", "F1-3", "F2-1"):
            s.add(i)
        yield s


def write_ledger(root, rows):
    with open(root / "ledger.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, ["timestamp", "step", "role", "cost_usd"])
        w.writeheader()
        w.writerows(rows)


def test_spent_today_sums_only_today(tmp_path):
    write_ledger(tmp_path, [
        {"timestamp": "2026-12-04T09:00:00", "step": "F1-1", "role": "planner", "cost_usd": "0.50"},
        {"timestamp": "2026-12-04T10:00:00", "step": "F1-1", "role": "implementer", "cost_usd": "1.25"},
        {"timestamp": "2026-12-03T23:59:00", "step": "F1-1", "role": "reviewer", "cost_usd": "9.00"},
    ])
    assert report.spent_today(tmp_path / "ledger.csv", NOW) == pytest.approx(1.75)


def test_spent_today_without_ledger_is_zero(tmp_path):
    assert report.spent_today(tmp_path / "no.csv", NOW) == 0.0


def test_status_text_shows_phase_current_step_and_spend(st, tmp_path):
    st.set_status("F1-1", "done")
    st.set_status("F1-2", "running")
    st.set_stage("F1-2", "implement")
    st.add_attempt("F1-2")
    write_ledger(tmp_path, [{"timestamp": "2026-12-04T09:00:00", "step": "F1-2", "role": "x", "cost_usd": "2.5"}])
    text = report.status_text(st, CFG, tmp_path, NOW)
    assert "Fase F1" in text and "1/3" in text
    assert "F1-2" in text and "implement" in text and "intentos 1" in text
    assert "$2.50" in text and "pausa" not in text.lower()


def test_status_text_lists_blocked_and_pause(st, tmp_path):
    st.set_status("F1-1", "blocked")
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "pause.flag").write_text("", encoding="utf-8")
    text = report.status_text(st, CFG, tmp_path, NOW)
    assert "Bloqueados: F1-1" in text and "en pausa" in text.lower()


def test_status_text_when_everything_is_done(st, tmp_path):
    for s in st.all():
        st.set_status(s.id, "done")
    assert "no queda nada" in report.status_text(st, CFG, tmp_path, NOW).lower()


def test_status_text_empty_database(tmp_path):
    with State(tmp_path / "e.db") as s:
        assert "sin pasos" in report.status_text(s, CFG, tmp_path, NOW).lower()


def test_budget_text_per_phase_and_step(st, tmp_path):
    st.add_cost("F1-1", 3.0)
    st.add_cost("F1-2", 4.0)
    st.set_status("F1-2", "running")
    st.add_cost("F2-1", 1.0)
    write_ledger(tmp_path, [{"timestamp": "2026-12-04T09:00:00", "step": "F1-1", "role": "x", "cost_usd": "2"}])
    text = report.budget_text(st, CFG, tmp_path, NOW)
    assert "F1: $7.00 de $50.00" in text and "F2: $1.00 de $50.00" in text
    assert "F1-2: $4.00 de $5.00" in text and "Hoy: $2.00" in text and "Total: $8.00" in text


def test_log_text_last_ten_lines(tmp_path):
    d = tmp_path / "runs" / "F1-1"
    d.mkdir(parents=True)
    (d / "log.md").write_text("\n".join(f"linea {i}" for i in range(25)) + "\n", encoding="utf-8")
    lines = report.log_text(tmp_path / "runs", "F1-1").splitlines()
    assert lines[0].startswith("F1-1") and lines[1:] == [f"linea {i}" for i in range(15, 25)]


def test_log_text_without_log_and_with_bad_id(tmp_path):
    assert "no hay registro" in report.log_text(tmp_path / "runs", "F1-1").lower()
    for bad in ("", "../x", "F1-1/../../etc", "foo", "F1"):
        assert "paso no válido" in report.log_text(tmp_path / "runs", bad).lower()


def test_status_text_counts_skipped_as_finished_and_lists_them(st, tmp_path):
    st.set_status("F1-1", "done")
    st.set_status("F1-2", "skipped")
    text = report.status_text(st, CFG, tmp_path, NOW)
    assert "1/3" in text and "1 saltado" in text and "Saltados: F1-2" in text


def test_status_text_all_done_or_skipped_is_finished(st, tmp_path):
    for s in st.all():
        st.set_status(s.id, "skipped" if s.id == "F1-2" else "done")
    text = report.status_text(st, CFG, tmp_path, NOW)
    assert "no queda nada" in text.lower() and "Saltados: F1-2" in text


def test_status_text_mentions_exhausted_credit_only_when_it_is(st, tmp_path):
    assert "crédito" not in report.status_text(st, CFG, tmp_path, NOW).lower()
    st.set_credit_exhausted(True)
    text = report.status_text(st, CFG, tmp_path, NOW)
    assert "créditos de api agotados" in text.lower() and "/credit on" in text


def test_credit_text_shows_and_changes_the_flag(st):
    assert "disponibles" in report.credit_text(st, "")
    assert "suscripción" in report.credit_text(st, "off") and st.credit_exhausted() is True
    assert "agotados" in report.credit_text(st, "")
    assert "reactivados" in report.credit_text(st, "on") and st.credit_exhausted() is False
    assert "Uso: /credit" in report.credit_text(st, "quizá")


# ---------- resumen diario ----------

def at(h, m=0, day=4):
    return datetime(2026, 12, day, h, m)


def test_summary_is_due_after_the_configured_time_once_per_day(st):
    cfg = {**CFG, "summary": {"at": "21:00"}}
    assert report.summary_due(st, cfg, at(20, 59)) is False
    assert report.summary_due(st, cfg, at(21, 0)) is True
    st.set_setting("summary_sent", "2026-12-04")
    assert report.summary_due(st, cfg, at(23, 0)) is False
    assert report.summary_due(st, cfg, at(21, 5, day=5)) is True


def test_summary_time_defaults_to_21_and_ignores_a_bad_value(st):
    assert report.summary_due(st, CFG, at(20, 0)) is False and report.summary_due(st, CFG, at(21, 0)) is True
    bad = {**CFG, "summary": {"at": "a las nueve"}}
    assert report.summary_due(st, bad, at(21, 0)) is True


def test_daily_summary_lists_done_steps_spend_and_each_decision_in_one_line(st, tmp_path):
    st.now = lambda: at(10)
    st.set_status("F1-1", "done")
    st.now = lambda: at(11)
    st.set_status("F1-2", "done")
    st.now = lambda: at(9, day=3)
    st.set_status("F1-3", "done")  # de ayer: no cuenta
    st.now = lambda: at(10)
    st.add_decision("F1-1", "planner", "Usa una lista en vez de una clase.")
    st.add_decision("F1-2", "loop", "Aprobado con 2 observaciones menores sin corregir.")
    write_ledger(tmp_path, [{"timestamp": "2026-12-04T09:00:00", "step": "F1-1", "role": "x", "cost_usd": "1.25"},
                            {"timestamp": "2026-12-03T09:00:00", "step": "F1-3", "role": "x", "cost_usd": "9"}])
    text = report.daily_summary_text(st, CFG, tmp_path, at(21))
    assert "F1-1, F1-2" in text and "F1-3" not in text.split("Gasto")[0]
    assert "$1.25" in text
    dec = [l for l in text.splitlines() if l.startswith("- F1-")]
    assert dec == ["- F1-1 · Usa una lista en vez de una clase.",
                   "- F1-2 · Aprobado con 2 observaciones menores sin corregir."]
    assert "/revisar" in text


def test_daily_summary_of_a_quiet_day(st, tmp_path):
    text = report.daily_summary_text(st, CFG, tmp_path, at(21))
    assert "Ningún paso" in text and "$0.00" in text and "Sin decisiones" in text


def test_reader_sends_the_summary_once_and_remembers_it(tmp_path):
    cfg = {**CFG, "summary": {"at": "21:00"}}
    with State(tmp_path / "s.db") as s:
        s.add("F1-1")
    reader = report.Reader(tmp_path / "s.db", cfg, tmp_path)
    assert reader.summary_if_due(at(20, 0)) is None
    first = reader.summary_if_due(at(21, 1))
    assert first and "Resumen" in first
    assert reader.summary_if_due(at(22, 0)) is None
    assert reader.summary_if_due(at(21, 1, day=5))


# ---------- /status explica por qué no hay paso en curso ----------

def test_status_text_says_waiting_for_ok(st, tmp_path):
    st.set_status("F1-1", "planning")
    st.set_stage("F1-1", "approve")
    text = report.status_text(st, CFG, tmp_path, NOW)
    assert "F1-1" in text and "Esperando tu OK" in text


def test_status_text_says_why_nothing_is_running_when_blocked(st, tmp_path):
    st.set_status("F1-1", "blocked")
    d = tmp_path / "runs" / "F1-1"
    d.mkdir(parents=True)
    (d / "log.md").write_text("2026-12-04 10:00 etapa plan\n2026-12-04 10:01 bloqueado: el rol planner tocó el repo\n",
                              encoding="utf-8", newline="\n")
    text = report.status_text(st, CFG, tmp_path, NOW)
    assert "Ningún paso en curso" in text and "bloqueado" in text and "F1-1" in text
    assert "el rol planner tocó el repo" in text


def test_status_text_says_paused_as_the_reason(st, tmp_path):
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "pause.flag").write_text("", encoding="utf-8")
    text = report.status_text(st, CFG, tmp_path, NOW)
    assert "Ningún paso en curso: pausado" in text


def test_status_text_says_usage_limit(st, tmp_path):
    st.set_status("F1-1", "running")
    with open(tmp_path / "ledger.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, ["timestamp", "step", "role", "outcome", "cost_usd"])
        w.writeheader()
        w.writerow({"timestamp": "2026-12-04T15:00:00", "step": "F1-1", "role": "implementer",
                    "outcome": "usage_limit", "cost_usd": "0"})
    assert "límite de uso" in report.status_text(st, CFG, tmp_path, NOW)


def test_status_text_counts_attempts_before_reopening(st, tmp_path):
    st.set_status("F1-2", "running")
    st.set_stage("F1-2", "implement")
    for _ in range(3):
        st.add_attempt("F1-2")
    st.add_fix("F1-2")
    st.reset_counters("F1-2", "reabierto")  # el reabrir no borra el historial
    st.add_attempt("F1-2")
    text = report.status_text(st, CFG, tmp_path, NOW)
    assert "intentos 1" in text and "4 intentos y 1 ronda en total" in text
