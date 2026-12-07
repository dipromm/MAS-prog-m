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
