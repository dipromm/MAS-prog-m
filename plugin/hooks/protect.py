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


def normalize(path):
    """Forma canónica comparable: minúsculas, barras '/', unidad como /c/..., sin '..'."""
    p = path.replace("\\", "/").lower()
    p = re.sub(r"^/mnt/([a-z])/", r"/\1/", p)
    p = re.sub(r"^([a-z]):/", r"/\1/", p)
    return posixpath.normpath(p)


def _inside(path, folder):
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def check_path(path, cwd, plugin=PLUGIN):
    """Motivo del bloqueo, o None si se puede editar `path` (relativa a `cwd`)."""
    if not path:
        return None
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
    reason = check_path(path, cwd)
    if reason:
        print(f"Bloqueado por protect.py: {reason}. Si el paso lo exige, déjalo en questions.md.",
              file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
