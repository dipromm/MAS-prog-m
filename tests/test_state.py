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
