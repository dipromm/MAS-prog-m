"""PreToolUse (Edit, Write): bloquea rutas protegidas y el propio plugin.

Entiende rutas con barras de Windows y de Linux (C:\\x, C:/x, /mnt/c/x, /c/x),
sin distinguir mayúsculas. Bloquear = exit 2 con el motivo en stderr.
"""
import json
import os
import posixpath
import re
import sys
from pathlib import Path

PROTECTED = ["data", "IA_OWL", "IA_JSON", "mazos/bloomburrow_jsonld", ".github"]
PLUGIN = Path(__file__).resolve().parent.parent
RUNS = PLUGIN.parent / "runs"
WRITE_ONLY_RUNS = {"planner", "reviewer", "summarizer"}  # roles que solo escriben en runs/<paso>/
STEP_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def normalize(path):
    """Forma canónica comparable: minúsculas, barras '/', unidad como /c/..., sin '..'."""
    p = path.replace("\\", "/").lower()
    p = re.sub(r"^/mnt/([a-z])/", r"/\1/", p)
    p = re.sub(r"^([a-z]):/", r"/\1/", p)
    return posixpath.normpath(p)


def _inside(path, folder):
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def _real(path):
    """Ruta absoluta con `..` y enlaces simbólicos resueltos, en forma canónica."""
    return normalize(os.path.realpath(path))


def _role_reason(path, cwd, role, step, runs_root):
    if not STEP_RE.match(step or ""):
        return f"el rol {role} no tiene un paso válido (MAS_STEP): no puede escribir"
    allowed = Path(runs_root) / step
    full = Path(path) if os.path.isabs(path) else Path(cwd or os.getcwd()) / path
    target = _real(full)
    folder = _real(allowed)
    if target != folder and _inside(target, folder):
        return None
    return f"el rol {role} solo puede escribir dentro de {allowed}{os.sep}"


def check_path(path, cwd, plugin=PLUGIN, role=None, step=None, runs_root=RUNS):
    """Motivo del bloqueo, o None si se puede editar `path` (relativa a `cwd`).

    Con `role` planner, reviewer o summarizer solo se permite runs/<step>/ (resuelta)."""
    if not path:
        return None
    if role in WRITE_ONLY_RUNS:
        return _role_reason(path, cwd, role, step, runs_root)
    p = path.replace("\\", "/")
    if not (p.startswith("/") or re.match(r"^[A-Za-z]:/", p)):
        p = f"{(cwd or os.getcwd()).replace(chr(92), '/')}/{p}"
    full = normalize(p)
    if _inside(full, normalize(str(plugin))):
        return "el plugin del piloto no se edita"
    base = normalize(cwd or os.getcwd())
    for folder in PROTECTED:
        if _inside(full, f"{base}/{folder.lower()}"):
            return f"{folder}/ es una ruta protegida"
    return None


def main():
    try:
        payload = json.load(sys.stdin)
        ti = payload.get("tool_input") or {}
        path = ti.get("file_path") or ti.get("notebook_path") or ""
        cwd = payload.get("cwd") or os.getcwd()
    except (ValueError, AttributeError):
        return 0
    sys.stderr.reconfigure(encoding="utf-8")  # en Windows el defecto es cp1252
    reason = check_path(path, cwd, role=os.environ.get("MAS_ROLE"),
                        step=os.environ.get("MAS_STEP"))
    if reason:
        print(f"Bloqueado por protect.py: {reason}. Si el paso lo exige, déjalo en questions.md.",
              file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
