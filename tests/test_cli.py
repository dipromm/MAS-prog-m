import subprocess
import sys

from mas.cli import main


def test_status_empty_db(tmp_path, capsys):
    assert main(["--db", str(tmp_path / "x.db"), "status"]) == 0
    assert "0 pasos" in capsys.readouterr().out


def test_python_dash_m(tmp_path):
    r = subprocess.run(
        [sys.executable, "-m", "mas", "--db", str(tmp_path / "x.db"), "status"],
        capture_output=True, text=True,
    )
    assert r.returncode == 0 and "0 pasos" in r.stdout
