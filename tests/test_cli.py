import subprocess
import sys
from pathlib import Path

from mas.cli import main
from mas.state import State

ROOT = Path(__file__).resolve().parent.parent


def run(tmp_path, *args):
    return main(["--db", str(tmp_path / "x.db"), *args])


def plan_args(tmp_path):
    return ["--plan", str(ROOT / "plan"), "--out", str(tmp_path / "out")]


def test_status_empty_db(tmp_path, capsys):
    assert run(tmp_path, "status") == 0
    assert "0 pasos" in capsys.readouterr().out


def test_python_dash_m(tmp_path):
    r = subprocess.run(
        [sys.executable, "-m", "mas", "--db", str(tmp_path / "x.db"), "status"],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert r.returncode == 0 and "0 pasos" in r.stdout


def test_next_returns_f1_1(tmp_path, capsys):
    assert run(tmp_path, *plan_args(tmp_path), "next") == 0
    assert capsys.readouterr().out.split()[0] == "F1-1"


def test_next_marks_f0_done_and_status(tmp_path, capsys):
    run(tmp_path, *plan_args(tmp_path), "next")
    capsys.readouterr()
    run(tmp_path, "status")
    out = capsys.readouterr().out
    assert "72 pasos" in out and "done: 8" in out and "pending: 64" in out
    assert "F0  8/8" in out and "F1  0/6" in out


def test_next_follows_state(tmp_path, capsys):
    run(tmp_path, *plan_args(tmp_path), "next")
    with State(tmp_path / "x.db") as st:
        st.set_status("F1-1", "done")
    capsys.readouterr()
    run(tmp_path, *plan_args(tmp_path), "next")
    assert capsys.readouterr().out.split()[0] == "F1-2"


def test_next_when_nothing_left(tmp_path, capsys):
    run(tmp_path, *plan_args(tmp_path), "next")
    with State(tmp_path / "x.db") as st:
        for s in st.all():
            st.set_status(s.id, "done")
    capsys.readouterr()
    assert run(tmp_path, *plan_args(tmp_path), "next") == 0
    assert "no quedan" in capsys.readouterr().out.lower()


def test_sync_generates_everything(tmp_path):
    out = tmp_path / "out"
    assert run(tmp_path, *plan_args(tmp_path), "sync") == 0
    assert len(list((out / "steps").glob("*.md"))) == 72
    assert (out / "policy.yaml").exists()
    assert (out / "ref" / "plan-maximo-rendimiento").is_dir()


def test_manual_step_stays_pending(tmp_path):
    run(tmp_path, *plan_args(tmp_path), "next")
    with State(tmp_path / "x.db") as st:
        assert st.get("F1-0").status == "pending"
