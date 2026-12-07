"""kill -9 de verdad (no una excepción simulada): el bucle se reanuda con una base y un repo reales.

Solo en POSIX (la prueba de M6 se hace en WSL2): en Windows no existe SIGKILL de grupo.
"""
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

import test_loop as T
from mas.state import State

pytestmark = [pytest.mark.slow, pytest.mark.skipif(sys.platform == "win32", reason="kill -9: solo POSIX (WSL2)")]
DRIVER = Path(__file__).parent / "kill9_driver.py"


def launch(work, env):
    return subprocess.Popen([sys.executable, str(DRIVER), str(work)], env=env, text=True, encoding="utf-8",
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)


def roles(log):
    if not log.exists():
        return []
    return [json.loads(l)["env"]["MAS_ROLE"] for l in log.read_text(encoding="utf-8").splitlines()]


def test_kill_9_mid_session_then_relaunch_finishes_the_phase(tmp_path):
    log, scen = tmp_path / "log.jsonl", tmp_path / "scenario.json"
    scen.write_text(json.dumps({
        "planner": [T.PLANNER_OK], "reviewer": [T.REVIEW_OK],
        "implementer": [{"mode": "sleep", "seconds": 300}, T.IMPL_OK],  # la 1.ª sesión se queda en vuelo
        "summarizer": [{"mode": "ok", "text": "x"}]}), encoding="utf-8")
    env = {**os.environ, "FAKE_CLAUDE_LOG": str(log), "FAKE_CLAUDE_SCENARIO": str(scen)}
    first = launch(tmp_path, env)
    try:
        deadline = time.time() + 60
        while "implementer" not in roles(log) and time.time() < deadline:
            time.sleep(0.2)
        assert "implementer" in roles(log), first.poll()
        os.killpg(first.pid, signal.SIGKILL)  # kill -9 al proceso y a su claude falso
        first.wait(10)
    finally:
        if first.poll() is None:
            os.killpg(first.pid, signal.SIGKILL)
    assert first.returncode == -signal.SIGKILL
    with State(tmp_path / "state.db") as st:  # el estado quedó a medias, no hecho
        assert [s.status for s in st.all()].count("done") == 0
    second = launch(tmp_path, env)
    out, err = second.communicate(timeout=300)
    assert second.returncode == 0 and "RESULT done" in out, err
    with State(tmp_path / "state.db") as st:
        assert [s.status for s in st.all()] == ["done"] * 3
        assert st.phase("F1")[0] == "merged"
    assert roles(log).count("planner") == 3  # el plan de F1-1 no se rehízo
