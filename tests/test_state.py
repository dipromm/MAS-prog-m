import pytest

from mas.state import State


@pytest.fixture
def st(tmp_path):
    s = State(tmp_path / "s.db")
    yield s
    s.close()


def test_empty(st):
    assert st.all() == []
    assert st.summary() == {"steps": 0, "by_status": {}, "cost": 0.0}


def test_add_and_get(st):
    st.add("F1-1")
    s = st.get("F1-1")
    assert (s.id, s.status, s.attempts, s.cost) == ("F1-1", "pending", 0, 0.0)
    assert st.get("nope") is None


def test_add_is_idempotent(st):
    st.add("F1-1")
    st.set_status("F1-1", "done")
    st.add("F1-1")
    assert st.get("F1-1").status == "done"


def test_status_attempts_cost(st):
    st.add("F1-1")
    st.set_status("F1-1", "running")
    assert st.add_attempt("F1-1") == 1
    assert st.add_attempt("F1-1") == 2
    st.add_cost("F1-1", 0.5)
    st.add_cost("F1-1", 0.25)
    s = st.get("F1-1")
    assert (s.status, s.attempts, s.cost) == ("running", 2, 0.75)


def test_invalid_status(st):
    st.add("F1-1")
    with pytest.raises(ValueError):
        st.set_status("F1-1", "bogus")


def test_unknown_step(st):
    with pytest.raises(KeyError):
        st.set_status("x", "done")


def test_persists(tmp_path):
    with State(tmp_path / "a" / "s.db") as s:
        s.add("F1-1")
        s.add_cost("F1-1", 1.0)
    with State(tmp_path / "a" / "s.db") as s:
        assert s.summary() == {"steps": 1, "by_status": {"pending": 1}, "cost": 1.0}


# ---------- M6: etapa, correcciones, fallos de CI y fases ----------

def test_stage_fixes_and_ci_fails(st):
    st.add("F1-1")
    s = st.get("F1-1")
    assert (s.stage, s.fixes, s.ci_fails) == ("", 0, 0)
    st.set_stage("F1-1", "review")
    assert st.add_fix("F1-1") == 1 and st.add_fix("F1-1") == 2
    assert st.add_ci_fail("F1-1") == 1
    s = st.get("F1-1")
    assert (s.stage, s.fixes, s.ci_fails) == ("review", 2, 1)


def test_reset_counters_keeps_stage_and_cost(st):
    st.add("F1-1")
    st.set_stage("F1-1", "implement")
    st.add_attempt("F1-1")
    st.add_fix("F1-1")
    st.add_ci_fail("F1-1")
    st.add_cost("F1-1", 1.5)
    st.reset_counters("F1-1")
    s = st.get("F1-1")
    assert (s.attempts, s.fixes, s.ci_fails, s.stage, s.cost) == (0, 0, 0, "implement", 1.5)


def test_stage_unknown_step(st):
    with pytest.raises(KeyError):
        st.set_stage("nope", "plan")


def test_phase_state_and_persistence(tmp_path):
    with State(tmp_path / "s.db") as s:
        assert s.phase("F1") is None
        s.set_phase("F1", "open")
        s.set_phase("F1", "pr", "https://x/pr/1")
        assert s.phase("F1") == ("pr", "https://x/pr/1")
        with pytest.raises(ValueError):
            s.set_phase("F1", "raro")
    with State(tmp_path / "s.db") as s:
        assert s.phase("F1") == ("pr", "https://x/pr/1")


def test_old_database_is_migrated(tmp_path):
    import sqlite3
    db = sqlite3.connect(tmp_path / "old.db")
    db.execute("CREATE TABLE steps (id TEXT PRIMARY KEY, status TEXT NOT NULL DEFAULT 'pending', "
               "attempts INTEGER NOT NULL DEFAULT 0, cost REAL NOT NULL DEFAULT 0)")
    db.execute("INSERT INTO steps (id, status, attempts, cost) VALUES ('F1-1', 'running', 2, 0.5)")
    db.commit()
    db.close()
    with State(tmp_path / "old.db") as s:
        got = s.get("F1-1")
        assert (got.status, got.attempts, got.cost, got.stage, got.fixes) == ("running", 2, 0.5, "", 0)


def test_skipped_is_a_valid_status(st):
    st.add("F1-1")
    st.set_status("F1-1", "skipped")
    assert st.get("F1-1").status == "skipped"


def test_credit_flag_defaults_to_available_and_persists(tmp_path):
    with State(tmp_path / "s.db") as st:
        assert st.credit_exhausted() is False
        st.set_credit_exhausted(True)
    with State(tmp_path / "s.db") as st:
        assert st.credit_exhausted() is True
        st.set_credit_exhausted(False)
        assert st.credit_exhausted() is False
