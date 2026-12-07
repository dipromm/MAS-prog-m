import ast
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEXT_CALLS = {"read_text", "write_text", "open"}


def test_every_text_io_call_sets_utf8():
    """Toda lectura/escritura de texto fija encoding='utf-8' (en Windows el defecto es cp1252)."""
    bad = []
    for f in [*ROOT.glob("mas/*.py"), *ROOT.glob("tests/*.py"), *ROOT.glob("plugin/hooks/*.py")]:
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if not isinstance(n, ast.Call):
                continue
            fn = n.func
            name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", "")
            if name not in TEXT_CALLS:
                continue
            if name == "open" and any(
                isinstance(a, ast.Constant) and "b" in str(a.value) for a in n.args[1:2]
            ):
                continue
            kw = {k.arg: k.value for k in n.keywords}
            enc = kw.get("encoding")
            if not (isinstance(enc, ast.Constant) and enc.value == "utf-8"):
                bad.append(f"{f.name}:{n.lineno} {name}")
    assert not bad, bad


def test_stdout_is_utf8_when_redirected(tmp_path):
    env = {**os.environ, "PYTHONIOENCODING": "", "PYTHONUTF8": "0"}
    r = subprocess.run(
        [sys.executable, "-m", "mas", "--db", str(tmp_path / "x.db"),
         "--plan", str(ROOT / "plan"), "--out", str(tmp_path / "o"), "next"],
        capture_output=True, env=env, cwd=ROOT,
    )
    assert r.returncode == 0
    assert "Guardarraíles".encode("utf-8") in r.stdout
