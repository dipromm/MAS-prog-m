"""Puertas de seguridad: secretos (gitleaks), ficheros ignorados y dependencias
(cargo audit, pip-audit). Se configuran en `gates.security` de config.yaml.

Fallan cerradas: si una herramienta activada falta o no responde, `fault="tool"`.
La salida nunca incluye el secreto: solo fichero, línea y regla.
"""
import json
import shutil
import tempfile
import tomllib
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath

from mas import gates
from mas.gates import Gate

DEFAULTS = {"gitleaks": True, "cargo_audit": True, "pip_audit": True, "ignored_files": True,
            "ignored_allow": []}
HINTS = {
    "gitleaks": "descarga el binario de https://github.com/gitleaks/gitleaks/releases y déjalo en ~/.local/bin",
    "cargo-audit": "cargo install cargo-audit --locked",
    "pip-audit": "pipx install pip-audit (o ~/.venvs/mas/bin/pip install pip-audit)",
}
SILENCERS = (".gitleaks.toml", ".gitleaksignore")  # un paso no puede cambiar lo que gitleaks ignora

# Ignorados que no cuentan: runs/, cachés y artefactos de build.
_BUILD_DIRS = {"__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".hypothesis", ".cache", "target",
               "build", "dist", ".venv", "venv", "node_modules", ".godot", "logs", "htmlcov", ".eggs"}
_BUILD_FILES = ("*.pyc", "*.pyo", "*.pyd", "*.so", "*.log", "*.import", ".coverage", ".coverage.*",
                "settings.local.json")


def settings(cfg):
    return {**DEFAULTS, **((cfg.get("gates") or {}).get("security") or {})}


def _git(repo, run, *args):
    code, out = run(["git", "-c", "core.quotepath=off", *args], repo, 120)
    if code != 0:
        raise gates.GateError(f"git {' '.join(args)} falló: {out}")
    return out


def _missing(name, tool):
    return Gate(name, False, f"falta `{tool}`: {HINTS[tool]}", fault="tool")


# ---------- secretos ----------

def secret_gate(repo, timeout=gates.TIMEOUT_S, run=gates.run_cmd, which=shutil.which):
    """gitleaks sobre lo que va a entrar en el commit (hace `git add -A`, como el commit)."""
    if not which("gitleaks"):
        return _missing("secretos", "gitleaks")
    _git(repo, run, "add", "-A")
    changed = _git(repo, run, "diff", "--cached", "--name-only", "--no-renames").splitlines()
    silenced = [p for p in changed if PurePosixPath(p.strip()).name in SILENCERS]
    if silenced:
        return Gate("secretos", False, "\n".join(f"- {p}: el paso no puede cambiar qué ignora gitleaks"
                                                 for p in silenced))
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "gitleaks.json"
        code, _ = run(["gitleaks", "git", "--staged", "--redact", "--no-banner", "--ignore-gitleaks-allow",
                       "--report-format", "json", "--report-path", str(report), "."], repo, timeout)
        try:
            found = json.loads(report.read_text(encoding="utf-8"))
            lines = [f"- {f['File']}:{f['StartLine']} ({f['RuleID']})" for f in found]
        except (OSError, ValueError, KeyError, TypeError):
            lines, code = [], code or 1
    if lines:
        return Gate("secretos", False, "\n".join(lines))
    if code != 0:  # la salida de gitleaks no se copia: podría llevar el secreto
        return Gate("secretos", False, f"gitleaks falló (código {code}) sin informe legible", fault="tool")
    return Gate("secretos", True)


# ---------- ficheros ignorados ----------

def ignored_files(repo, run=gates.run_cmd):
    """Ficheros sin versionar que .gitignore deja fuera."""
    out = _git(repo, run, "ls-files", "--others", "--ignored", "--exclude-standard")
    return {line for line in out.splitlines() if line}


def _is_artifact(path, allow):
    p = PurePosixPath(path)
    return (p.parts[0] == gates.IGNORED_DIR
            or any(d in _BUILD_DIRS or d.endswith(".egg-info") for d in p.parts[:-1])
            or any(fnmatch(p.name, pat) for pat in _BUILD_FILES)
            or any(fnmatch(path, pat) for pat in allow))


def ignored_gate(repo, before, allow=(), run=gates.run_cmd):
    """Falla si hay ficheros ignorados que no estaban en `before` y no son artefactos."""
    new = sorted(p for p in ignored_files(repo, run) - set(before) if not _is_artifact(p, allow))
    if not new:
        return Gate("ignorados", True)
    return Gate("ignorados", False, "Ficheros nuevos que .gitignore deja fuera del commit (añade una "
                                    "excepción `!ruta` o bórralos):\n" + "\n".join(f"- {p}" for p in new[:30]))


# ---------- dependencias ----------

def _manifests(paths):
    """(Cargo.lock, pyproject/requirements) de una lista de rutas del repo."""
    cargo = [p for p in paths if PurePosixPath(p).name == "Cargo.lock"]
    python = [p for p in paths if PurePosixPath(p).name == "pyproject.toml"
              or fnmatch(PurePosixPath(p).name, "requirements*.txt")]
    return cargo, python


def deps_changed(repo, base, run=gates.run_cmd):
    """¿El paso toca ficheros de dependencias respecto a `base` (su rama de fase)?
    Los ficheros nuevos cuentan porque la puerta del diff ya hizo `git add -N`."""
    out = _git(repo, run, "diff", "--name-only", "--no-renames", base)
    cargo, python = _manifests(out.splitlines())
    return bool(cargo or python) or any(PurePosixPath(p).name == "Cargo.toml" for p in out.splitlines())


def _tree(repo, run):
    out = _git(repo, run, "ls-files", "--cached", "--others", "--exclude-standard")
    return [p for p in out.splitlines() if (Path(repo) / p).is_file()]


def _requirements(path, text):
    """Líneas de requirements que audita pip-audit (sin el propio proyecto ni rutas locales)."""
    if PurePosixPath(path).name != "pyproject.toml":
        return [l.strip() for l in text.splitlines()
                if l.strip() and not l.strip().startswith(("#", "-e", "-r", "-c", ".", "/"))]
    project = tomllib.loads(text).get("project") or {}
    deps = list(project.get("dependencies") or [])
    for extra in (project.get("optional-dependencies") or {}).values():
        deps += extra
    own = str(project.get("name") or "").lower()
    return [d for d in deps if d.split("[")[0].strip().lower() != own]


class _ToolError(Exception):
    pass


def _audit(tool, text, tmp, timeout, run):
    """{"paquete: aviso"} de un manifiesto (texto de Cargo.lock o de requirements)."""
    if not text.strip():
        return set()
    src, report = Path(tmp) / ("Cargo.lock" if tool == "cargo-audit" else "requirements.txt"), Path(tmp) / "r.json"
    src.write_text(text, encoding="utf-8", newline="\n")
    report.unlink(missing_ok=True)
    if tool == "cargo-audit":
        code, out = run(["cargo-audit", "audit", "--json", "-f", str(src)], tmp, timeout)
    else:
        code, out = run(["pip-audit", "-r", str(src), "-f", "json", "-o", str(report),
                         "--progress-spinner", "off"], tmp, timeout)
    try:
        if tool == "cargo-audit":
            data = json.loads(next(l for l in out.splitlines() if l.startswith("{")))
            return {f"{v['package']['name']}: {v['advisory']['id']}" for v in data["vulnerabilities"]["list"]}
        data = json.loads(report.read_text(encoding="utf-8"))
        return {f"{d['name']}: {v['id']}" for d in data["dependencies"] for v in d.get("vulns", [])}
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        raise _ToolError(f"{tool} falló (código {code}):\n{gates.trim(out, 15)}") from None


def audit_gate(repo, base, opts, timeout=gates.TIMEOUT_S, run=gates.run_cmd, which=shutil.which):
    """Audita el árbol y `base` (main). Las vulnerabilidades nuevas bloquean; las de `base` van en warnings."""
    cargo, python = _manifests(_tree(repo, run))
    jobs = [(t, files) for t, key, files in (("cargo-audit", "cargo_audit", cargo),
                                             ("pip-audit", "pip_audit", python)) if opts[key] and files]
    if not jobs:
        return Gate("dependencias", True, skipped=True)
    in_base = set(_git(repo, run, "ls-tree", "-r", "--name-only", base).splitlines())
    new, old = set(), set()
    try:
        for tool, files in jobs:
            if not which(tool):
                return _missing("dependencias", tool)
            for path in files:
                head = (Path(repo) / path).read_text(encoding="utf-8")
                prev = _git(repo, run, "show", f"{base}:{path}") if path in in_base else ""
                if tool == "pip-audit":
                    head = "\n".join(_requirements(path, head))
                    prev = "\n".join(_requirements(path, prev))
                with tempfile.TemporaryDirectory() as tmp:
                    now = _audit(tool, head, tmp, timeout, run)
                    was = now if prev.strip() == head.strip() else _audit(tool, prev, tmp, timeout, run)
                new |= {f"{path}: {v}" for v in now - was}
                old |= {f"{path}: {v}" for v in now & was}
    except (_ToolError, tomllib.TOMLDecodeError) as e:
        return Gate("dependencias", False, str(e), fault="tool")
    warnings = tuple(sorted(old))
    if new:
        return Gate("dependencias", False, "Vulnerabilidades nuevas respecto a main:\n"
                    + "\n".join(f"- {v}" for v in sorted(new)), warnings=warnings)
    return Gate("dependencias", True, warnings=warnings)


# ---------- mas-check ----------

def missing_message(repo, opts, run=gates.run_cmd, which=None):
    """Qué herramientas de seguridad necesita `repo` y faltan, con cómo instalarlas ("" si ninguna)."""
    which = which or shutil.which
    code, _ = run(["git", "rev-parse", "--git-dir"], repo, 60)
    if code != 0:
        return ""
    cargo, python = _manifests(_tree(repo, run))
    needed = [t for t, on in (("gitleaks", opts["gitleaks"]), ("cargo-audit", opts["cargo_audit"] and cargo),
                              ("pip-audit", opts["pip_audit"] and python)) if on]
    return "\n".join(f"falta `{t}`: {HINTS[t]}" for t in needed if not which(t))
