"""bin/mas-start: arranca `mas run` en una sesión tmux llamada «mas»; si ya existe, no hace nada."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="tmux y bash: solo POSIX (WSL2)")
SCRIPT = Path(__file__).resolve().parent.parent / "bin" / "mas-start"


@pytest.fixture
def world(tmp_path):
    bin_dir, venv = tmp_path / "fakebin", tmp_path / "venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "bin" / "activate").write_text("# venv falso\n", encoding="utf-8")
    bin_dir.mkdir()
    log = tmp_path / "tmux.log"
    tmux = bin_dir / "tmux"
    tmux.write_text('#!/bin/bash\necho "$@" >> "$FAKE_TMUX_LOG"\n'
                    '[ "$1" = has-session ] && exit "${FAKE_TMUX_HAS:-1}"\nexit 0\n', encoding="utf-8")
    tmux.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "FAKE_TMUX_LOG": str(log),
           "MAS_VENV": str(venv), "HOME": str(tmp_path)}

    def run(*args, has=1, **over):
        e = {**env, "FAKE_TMUX_HAS": str(has), **over}
        r = subprocess.run(["bash", str(SCRIPT), *args], env=e, capture_output=True, text=True, encoding="utf-8")
        return r, (log.read_text(encoding="utf-8").splitlines() if log.exists() else [])
    return run, venv


def test_starts_mas_run_in_a_detached_tmux_session_named_mas_with_the_venv(world):
    run, venv = world
    r, calls = run()
    assert r.returncode == 0, r.stderr
    new = [c for c in calls if c.startswith("new-session")]
    assert len(new) == 1 and "-d" in new[0] and "-s mas" in new[0]
    assert f"{venv}/bin/activate" in new[0] and "python -u -m mas run" in new[0]
    assert " -c " in new[0] and str(SCRIPT.parent.parent) in new[0]  # arranca en la raíz de MAS


def test_does_nothing_if_the_session_already_exists(world):
    run, _ = world
    r, calls = run(has=0)
    assert r.returncode == 0 and "ya existe" in r.stdout
    assert not [c for c in calls if c.startswith("new-session")]


def test_forwards_arguments_to_mas_run(world):
    run, _ = world
    _, calls = run("--phase", "F1")
    assert "python -u -m mas run --phase F1" in [c for c in calls if c.startswith("new-session")][0]


def test_fails_clearly_without_the_venv(world, tmp_path):
    run, _ = world
    r, calls = run(MAS_VENV=str(tmp_path / "sin-venv"))
    assert r.returncode != 0 and "venv" in r.stderr.lower()
    assert not [c for c in calls if c.startswith("new-session")]
