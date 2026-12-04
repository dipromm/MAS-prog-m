"""Puertas del paso: mas-check, comando de «Hecho cuando» y análisis del diff.

Cada puerta devuelve un `Gate`. Las comprobaciones solo cuentan fallos: si todo
va bien la salida está vacía. Sirve de motor a `bin/mas-check` y `bin/mas-test`.
"""
import os
import re
import shutil
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

MAX_LINES = 40
TIMEOUT_S = 900

# Espejo de PROTECTED en plugin/hooks/protect.py (también va en config.yaml: gates.protected).
PROTECTED = ["data", "IA_OWL", "IA_JSON", "mazos/bloomburrow_jsonld", ".github"]

_SKIP_RE = re.compile(
    r"pytest\.mark\.(?:skip|skipif|xfail)\b|pytest\.(?:skip|xfail)\s*\(|"
    r"\bunittest\.(?:skip|skipIf|skipUnless|expectedFailure)\b|#\[\s*ignore\b")
_ASSERT_RE = re.compile(r"\b(?:assert|assert_eq|assert_ne|debug_assert\w*)\b")
# Un comando de «Hecho cuando» es un `código` en línea que empieza por un ejecutable conocido.
_EXE_RE = re.compile(
    r"^(?:python3?|pytest|cargo|pip|maturin|engine-cli|ruff|npm|node|bash|sh|make|mas)\b")
_CODE_RE = re.compile(r"`([^`\n]+)`")
_FORBIDDEN_RE = re.compile(r"\bgit\s+(?:push|merge|rebase|reset|clean|tag)\b")


class GateError(RuntimeError):
    pass


@dataclass(frozen=True)
class Gate:
    name: str
    ok: bool
    output: str = ""
    skipped: bool = False


def trim(text, max_lines=MAX_LINES):
    """Últimas `max_lines` líneas no vacías del final, sin espacios sobrantes."""
    lines = text.strip().splitlines()
    return "\n".join(lines[-max_lines:])


def run_cmd(argv, cwd, timeout=TIMEOUT_S, shell=False):
    """(código, salida) de un comando. Si no existe o se pasa de tiempo, código 1 y el motivo."""
    try:
        r = subprocess.run(argv, cwd=cwd, shell=shell, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return 1, f"tiempo agotado ({timeout} s): {argv}"
    except OSError as e:
        return 1, f"no se pudo ejecutar {argv}: {e}"
    return r.returncode, f"{r.stdout}\n{r.stderr}".strip()


# ---------- mas-check ----------

def _uses_ruff(repo):
    py = Path(repo) / "pyproject.toml"
    return (py.is_file() and "[tool.ruff" in py.read_text(encoding="utf-8")) \
        or (Path(repo) / "ruff.toml").is_file()


def _pytest_fast_args(repo):
    py = Path(repo) / "pyproject.toml"
    text = py.read_text(encoding="utf-8") if py.is_file() else ""
    return ["-m", "fast"] if re.search(r"^\s*fast\s*:|\"fast:", text, re.M) else []


def plan_check(repo, which=shutil.which, test_args=(), only_fast=True):
    """Pasos [(nombre, argv)] de mas-check según el proyecto.

    `only_fast=False` quita el filtro `-m fast`.
    Python: `ruff format --check` y `ruff check` (si hay configuración ruff y el
    ejecutable) y `pytest -m fast` (o `pytest` si no hay marcador `fast`).
    Rust: `cargo fmt --check`, `cargo clippy` y `cargo test`. Lo que no esté instalado se omite.
    """
    repo = Path(repo)
    steps = []
    if (repo / "Cargo.toml").is_file() and which("cargo"):
        steps += [("formato", ["cargo", "fmt", "--check"]),
                  ("lint", ["cargo", "clippy", "--all-targets", "-q", "--", "-D", "warnings"])]
        steps.append(("tests", ["cargo", "test", "-q", *test_args]))
    py_project = any((repo / f).is_file() for f in ("pyproject.toml", "pytest.ini", "setup.cfg"))
    if py_project:
        if _uses_ruff(repo) and which("ruff"):
            steps += [("formato", ["ruff", "format", "--check", "-q"]),
                      ("lint", ["ruff", "check", "-q"])]
        extra = list(test_args) or (_pytest_fast_args(repo) if only_fast else [])
        steps.append(("tests", [sys.executable, "-m", "pytest", "-q", "--tb=short",
                                "-p", "no:cacheprovider", *extra]))
    return steps


def _is_ok(name, code):
    # pytest sale con 5 si no recoge ningún test: no es un fallo.
    return code == 0 or (name == "tests" and code == 5)


def check(repo, steps=None, timeout=TIMEOUT_S):
    """Ejecuta los pasos de mas-check; para en el primero que falla."""
    steps = plan_check(repo) if steps is None else steps
    if not steps:
        return Gate("mas-check", True, skipped=True)
    for name, argv in steps:
        code, out = run_cmd(argv, repo, timeout)
        if not _is_ok(name, code):
            return Gate("mas-check", False, f"[{name}] falla ({' '.join(map(str, argv))})\n{trim(out)}")
    return Gate("mas-check", True)


def _finish(gate):
    if not gate.ok:
        print(gate.output)
        return 1
    return 0


def main_check(argv=None, cwd=None):
    """bin/mas-check: formato, lint y tests rápidos; solo imprime el fallo."""
    return _finish(check(cwd or os.getcwd()))


def main_test(argv=None, cwd=None):
    """bin/mas-test [args]: todos los tests (o los que digan los args); solo imprime fallos."""
    cwd = cwd or os.getcwd()
    steps = [s for s in plan_check(cwd, test_args=argv or (), only_fast=False) if s[0] == "tests"]
    return _finish(check(cwd, steps))


# ---------- comando de «Hecho cuando» ----------

def done_commands(hecho_cuando):
    """Comandos ejecutables citados en el texto de «Hecho cuando» (en el orden del texto)."""
    out = []
    for m in _CODE_RE.finditer(hecho_cuando or ""):
        cmd = m.group(1).strip()
        if _EXE_RE.match(cmd) and "<" not in cmd and not _FORBIDDEN_RE.search(cmd):
            out.append(cmd)
    return out


def run_done(repo, hecho_cuando, timeout=TIMEOUT_S):
    """Ejecuta los comandos de «Hecho cuando». Sin comandos, la puerta se omite (decide el revisor)."""
    cmds = done_commands(hecho_cuando)
    if not cmds:
        return Gate("hecho-cuando", True, "la ficha no cita ningún comando", skipped=True)
    for cmd in cmds:
        code, out = run_cmd(cmd, repo, timeout, shell=True)
        if code != 0:
            return Gate("hecho-cuando", False, f"`{cmd}` sale con {code}\n{trim(out)}")
    return Gate("hecho-cuando", True)


# ---------- diff contra la rama de fase ----------

def _norm(path):
    return path.replace("\\", "/").strip("/").lower()


def protected_touched(paths, protected=PROTECTED):
    """Rutas de `paths` que caen dentro de una ruta protegida."""
    prot = [_norm(p) for p in protected]
    hits = []
    for p in paths:
        n = _norm(p)
        if any(n == q or n.startswith(q + "/") for q in prot):
            hits.append(p)
    return hits


def analyze_diff(diff, protected=PROTECTED):
    """Problemas de un diff unificado: skip/xfail/ignore nuevos, asserts borrados, protegidos.

    Los asserts se cuentan por fichero: es problema si se quitan más de los que se añaden
    (reescribir un assert en el mismo fichero no cuenta).
    """
    problems, files = [], []
    added, removed = defaultdict(int), defaultdict(int)
    cur = None
    in_hunk = False
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            cur, in_hunk = None, False
        elif line.startswith("@@"):
            in_hunk = True
        elif not in_hunk and line.startswith("--- "):
            old = line[4:].split("\t")[0]
            cur = old[2:] if old.startswith("a/") else None
            if cur:
                files.append(cur)
        elif not in_hunk and line.startswith("+++ "):
            new = line[4:].split("\t")[0]
            if new.startswith("b/"):
                cur = new[2:]
                files.append(cur)
        elif line.startswith("+") and cur:
            if _SKIP_RE.search(line):
                problems.append(f"skip/xfail/ignore nuevo en {cur}: {line[1:].strip()}")
            if _ASSERT_RE.search(line):
                added[cur] += 1
        elif line.startswith("-") and cur and _ASSERT_RE.search(line):
            removed[cur] += 1
    for f, n in removed.items():
        if n > added.get(f, 0):
            problems.append(f"asserts borrados en {f}: {n - added.get(f, 0)}")
    for p in sorted(set(protected_touched(files, protected))):
        problems.append(f"fichero protegido modificado: {p}")
    return problems


def check_diff(repo, base, protected=PROTECTED, timeout=120):
    """Compara el árbol de trabajo con `base` (la rama de fase). Ver `analyze_diff`.

    Marca los ficheros nuevos con `git add -N` para que entren en el diff; no hace commit.
    """
    code, out = run_cmd(["git", "add", "-N", "."], repo, timeout)
    if code != 0:
        raise GateError(f"git add -N falló: {out}")
    code, diff = run_cmd(["git", "-c", "core.quotepath=off", "diff", "--no-color", "-U0", "-M", base],
                         repo, timeout)
    if code != 0:
        raise GateError(f"git diff contra {base} falló: {diff}")
    # run_cmd junta stderr; en un diff correcto está vacío salvo avisos de saltos de línea.
    diff = "\n".join(l for l in diff.splitlines() if not l.startswith("warning:"))
    # Renombres: con -M `--- a/x` / `+++ b/y` cubren ambos nombres; los borrados quedan como a/x.
    problems = analyze_diff(diff, protected)
    if problems:
        return Gate("diff", False, "\n".join(problems))
    return Gate("diff", True)

