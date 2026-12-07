"""Stop: antes de que el implementador termine, ejecuta `mas-check` rápido.

Si falla, devuelve el fallo recortado y le obliga a seguir ({"decision": "block"}).
No hace nada si `stop_hook_active` es true (evita el bucle), si el árbol de
trabajo está limpio (planificador, revisor, resumidor) o si no hay comando de
comprobación. El comando es $MAS_CHECK_CMD o, por defecto, `bin/mas-check` de
MAS-prog-m (carpeta $MAS_BIN si se define).
"""
import json
import os
import subprocess
import sys
from pathlib import Path

MAX_LINES = 40
TIMEOUT_S = 600
ROOT = Path(__file__).resolve().parent.parent.parent


def check_command():
    env = os.environ.get("MAS_CHECK_CMD")
    if env:
        return env  # cadena: se ejecuta con shell, igual en Windows y en Linux
    bin_dir = Path(os.environ.get("MAS_BIN") or ROOT / "bin")
    names = ("mas-check.cmd", "mas-check", "mas-check.py") if os.name == "nt"         else ("mas-check", "mas-check.py", "mas-check.cmd")
    for name in names:
        f = bin_dir / name
        if f.is_file():
            return [sys.executable, str(f)] if f.suffix == ".py" else [str(f)]
    return None


def run_check(cwd):
    """(código, salida) de mas-check; (0, '') si no se puede ejecutar."""
    cmd = check_command()
    if not cmd:
        return 0, ""
    try:
        r = subprocess.run(cmd, shell=isinstance(cmd, str), cwd=cwd or None, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        return 0, ""
    return r.returncode, f"{r.stdout}\n{r.stderr}".strip()


def is_dirty(cwd):
    try:
        r = subprocess.run(["git", "status", "--porcelain"], cwd=cwd or None,
                           capture_output=True, text=True, encoding="utf-8", timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0 and bool(r.stdout.strip())


def decide(payload, check=run_check, dirty=is_dirty):
    """Dict de bloqueo, o None si puede terminar."""
    if payload.get("stop_hook_active"):
        return None
    cwd = payload.get("cwd")
    if not dirty(cwd):
        return None
    code, out = check(cwd)
    if code == 0:
        return None
    tail = "\n".join(out.splitlines()[-MAX_LINES:])
    return {"decision": "block",
            "reason": f"mas-check falla; corrígelo antes de terminar:\n{tail}"}


def main():
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 0
    out = decide(payload if isinstance(payload, dict) else {})
    if out:
        sys.stdout.reconfigure(encoding="utf-8")
        print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
