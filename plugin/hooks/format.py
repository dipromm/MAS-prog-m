"""PostToolUse (Edit, Write): formatea el fichero tocado y no imprime nada.

`.rs` con rustfmt, `.py` con ruff format. Si la herramienta no está instalada o
falla (p. ej. a mitad de una edición con sintaxis rota), no hace nada: el
formato lo comprueba después `mas-check`.
"""
import json
import shutil
import subprocess
import sys


def format_command(path, which=shutil.which):
    ext = path.replace("\\", "/").rsplit(".", 1)[-1].lower() if "." in path else ""
    if ext == "rs":
        exe = which("rustfmt")
        return [exe, "--edition", "2021", path] if exe else None
    if ext == "py":
        exe = which("ruff")
        return [exe, "format", "-q", path] if exe else None
    return None


def main():
    try:
        payload = json.load(sys.stdin)
        path = (payload.get("tool_input") or {}).get("file_path") or ""
    except (ValueError, AttributeError):
        return 0
    cmd = format_command(path) if path else None
    if cmd:
        try:
            subprocess.run(cmd, capture_output=True, timeout=60, cwd=payload.get("cwd") or None)
        except (OSError, subprocess.SubprocessError):
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
