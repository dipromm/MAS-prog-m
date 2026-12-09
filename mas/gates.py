"""Puertas del paso: mas-check, comando de «Hecho cuando» y análisis del diff.

Cada puerta devuelve un `Gate`. Las comprobaciones solo cuentan fallos: si todo
va bien la salida está vacía. Sirve de motor a `bin/mas-check` y `bin/mas-test`.
"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

MAX_LINES = 40
TIMEOUT_S = 900

ROOT = Path(__file__).resolve().parent.parent
PROTECTED_FILE = ROOT / "plugin" / "protected.json"  # única fuente; config.yaml: paths.protected


def load_protected(path=PROTECTED_FILE):
    """Rutas protegidas desde plugin/protected.json (la misma lista que lee protect.py)."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, list) or not data or not all(isinstance(x, str) for x in data):
        raise GateError(f"{path}: debe ser una lista no vacía de rutas")
    return data


PROTECTED = load_protected()

_SKIP_RE = re.compile(
    r"pytest\.mark\.(?:skip|skipif|xfail)\b|pytest\.(?:skip|xfail)\s*\(|"
    r"\bunittest\.(?:skip|skipIf|skipUnless|expectedFailure)\b|#\[\s*ignore\b")
_ASSERT_RE = re.compile(r"\b(?:assert|assert_eq|assert_ne|debug_assert\w*)\b")
# Un comando de «Hecho cuando» es un `código` en línea que empieza por un ejecutable conocido.
_EXE_RE = re.compile(
    r"^(?:python3?|pytest|cargo|pip|maturin|engine-cli|ruff|npm|node|bash|sh|make|mas)\b")
_CODE_RE = re.compile(r"`([^`\n]+)`")
# Lo que no puede ir en `## Comprobación`: git que publica o reescribe, red (gh, git fetch, curl, wget,
# pip download) y git diff --exit-code (las puertas corren antes del commit del paso).
_FORBIDDEN_RE = re.compile(
    r"\bgit\s+(?:push|merge|rebase|reset|clean|tag|fetch)\b"
    r"|\bgit\s+diff\b[^\n;&|]*--exit-code"
    r"|(?:^|[\s;&|(])(?:gh|curl|wget)(?:\s|$)"
    r"|\bpip3?\s+download\b")


class GateError(RuntimeError):
    pass


@dataclass(frozen=True)
class Gate:
    name: str
    ok: bool
    output: str = ""
    skipped: bool = False
    fault: str = ""  # "planner": falla plan.md; "tool": falta o falla una herramienta (no es del código)
    warnings: tuple = ()  # avisos que no bloquean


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

def _read(repo, name):
    f = Path(repo) / name
    return f.read_text(encoding="utf-8") if f.is_file() else ""


def _uses_ruff(repo):
    """Motivo por el que el proyecto usa ruff, o None."""
    if "[tool.ruff" in _read(repo, "pyproject.toml"):
        return "[tool.ruff] en pyproject.toml"
    if (Path(repo) / "ruff.toml").is_file():
        return "ruff.toml"
    return None


def _pytest_fast(repo):
    return bool(re.search(r"^\s*fast\s*:|\"fast:", _read(repo, "pyproject.toml"), re.M))


def _uses_pytest(repo):
    """Motivo por el que el proyecto usa pytest, o None."""
    if _pytest_fast(repo):
        return "marcador fast en pyproject.toml"
    if "[tool.pytest" in _read(repo, "pyproject.toml"):
        return "[tool.pytest] en pyproject.toml"
    if (Path(repo) / "pytest.ini").is_file() or "[tool:pytest]" in _read(repo, "setup.cfg"):
        return "configuración de pytest"
    if (Path(repo) / "tests").is_dir():
        return "carpeta tests/"
    return None


def required_tools(repo, tests_only=False):
    """[(herramienta, motivo)] que el proyecto usa y por tanto deben estar instaladas."""
    repo, tools = Path(repo), []
    if (repo / "Cargo.toml").is_file():
        tools.append(("cargo", "Cargo.toml"))
    reason = None if tests_only else _uses_ruff(repo)
    if reason:
        tools.append(("ruff", reason))
    reason = _uses_pytest(repo)
    if reason:
        tools.append(("pytest", reason))
    return tools


def _python():
    """Intérprete para pytest: el del venv del repo objetivo (MAS_TARGET_PYTHON) o el de este proceso."""
    return os.environ.get("MAS_TARGET_PYTHON") or sys.executable


def _has_pytest():
    target = os.environ.get("MAS_TARGET_PYTHON")
    if not target:
        return importlib.util.find_spec("pytest") is not None
    try:
        return subprocess.run([target, "-c", "import pytest"], capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def plan_check(repo, test_args=(), only_fast=True):
    """Pasos [(nombre, argv)] de mas-check, solo de lo que el proyecto usa.

    Rust (Cargo.toml): `cargo fmt --check`, `cargo clippy` y `cargo test`.
    Python: `ruff format --check` y `ruff check` si hay configuración ruff, y `pytest -m fast`
    (o `pytest` sin marcador `fast`) si usa pytest. `only_fast=False` quita el filtro `-m fast`.
    Que las herramientas estén instaladas lo comprueba `check` (si faltan, falla).
    """
    repo = Path(repo)
    steps = []
    if (repo / "Cargo.toml").is_file():
        steps += [("formato", ["cargo", "fmt", "--check"]),
                  ("lint", ["cargo", "clippy", "--all-targets", "-q", "--", "-D", "warnings"]),
                  ("tests", ["cargo", "test", "-q", *test_args])]
    if _uses_ruff(repo):
        steps += [("formato", ["ruff", "format", "--check", "-q"]),
                  ("lint", ["ruff", "check", "-q"])]
    if _uses_pytest(repo):
        extra = list(test_args) or (["-m", "fast"] if only_fast and _pytest_fast(repo) else [])
        steps.append(("tests", [_python(), "-m", "pytest", "-q", "--tb=short",
                                "-p", "no:cacheprovider", *extra]))
    return steps


def _is_ok(name, code):
    # pytest sale con 5 si no recoge ningún test: no es un fallo.
    return code == 0 or (name == "tests" and code == 5)


def missing_tools(tools, which=shutil.which, has_pytest=_has_pytest):
    return [(t, why) for t, why in tools
            if not (has_pytest() if t == "pytest" else which(t))]


def check(repo, steps=None, tools=None, timeout=TIMEOUT_S, which=shutil.which, has_pytest=_has_pytest):
    """Ejecuta mas-check; para en el primer paso que falla.

    Sin `steps` los deduce del proyecto, y entonces también exige sus herramientas: si el
    proyecto usa cargo, ruff o pytest y no están instalados, la puerta FALLA (no se omite).
    """
    if steps is None:
        steps = plan_check(repo)
        tools = required_tools(repo) if tools is None else tools
    missing = missing_tools(tools or [], which, has_pytest)
    if missing:
        lines = [f"falta la herramienta `{t}`: el proyecto la usa ({why}) y no está instalada"
                 for t, why in missing]
        return Gate("mas-check", False, "\n".join(lines))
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
    """bin/mas-check: herramientas de seguridad, formato, lint y tests rápidos; solo imprime el fallo."""
    cwd = cwd or os.getcwd()
    missing = _missing_security(cwd)
    if missing:
        return _finish(Gate("mas-check", False, missing))
    return _finish(check(cwd))


def _missing_security(cwd):
    """Herramientas de seguridad que faltan según `gates.security` (MAS_CONFIG o config.yaml de MAS)."""
    import yaml

    from mas import security  # aquí: security importa este módulo
    path = Path(os.environ.get("MAS_CONFIG") or ROOT / "config.yaml")
    cfg = yaml.safe_load(path.read_text(encoding="utf-8")) if path.is_file() else {}
    return security.missing_message(cwd, security.settings(cfg or {}))


def main_test(argv=None, cwd=None):
    """bin/mas-test [args]: todos los tests (o los que digan los args); solo imprime fallos."""
    cwd = cwd or os.getcwd()
    steps = [s for s in plan_check(cwd, test_args=argv or (), only_fast=False) if s[0] == "tests"]
    return _finish(check(cwd, steps, required_tools(cwd, tests_only=True)))


# ---------- comprobación del paso: plan.md y, de respaldo, la ficha ----------

_COMPROBACION_RE = re.compile(r"^##\s+comprobaci[oó]n\s*$", re.I | re.M)
_FENCE_RE = re.compile(r"^```[^\n]*\n(.*?)^```", re.S | re.M)


def plan_commands(plan):
    """Comandos del bloque de código de «## Comprobación» de plan.md.

    None si la sección no existe; [] si existe pero sin comandos. Un comando por línea;
    se ignoran líneas vacías y comentarios (#).
    """
    m = _COMPROBACION_RE.search(plan or "")
    if not m:
        return None
    rest = plan[m.end():]
    nxt = re.search(r"^##\s", rest, re.M)
    section = rest[:nxt.start()] if nxt else rest
    cmds = []
    for block in _FENCE_RE.findall(section):
        cmds += [l.strip() for l in block.splitlines() if l.strip() and not l.strip().startswith("#")]
    return cmds


def done_commands(hecho_cuando):
    """Respaldo: comandos entre backticks en «Hecho cuando» de la ficha, en orden."""
    out = []
    for m in _CODE_RE.finditer(hecho_cuando or ""):
        cmd = m.group(1).strip()
        if _EXE_RE.match(cmd) and "<" not in cmd and not _FORBIDDEN_RE.search(cmd):
            out.append(cmd)
    return out


def _planner_fault(msg):
    return Gate("hecho-cuando", False, msg, fault="planner")


def plan_fault(plan):
    """Motivo por el que el plan.md no cumple el contrato de comprobación, o None si está bien."""
    cmds = plan_commands(plan)
    if cmds is None:
        return "plan.md no tiene la sección `## Comprobación`"
    if not cmds:
        return "la sección `## Comprobación` de plan.md no trae ningún comando"
    bad = [c for c in cmds if _FORBIDDEN_RE.search(c)]
    if bad:
        return (f"comando prohibido en `## Comprobación`: {bad[0]}. Solo comandos locales y deterministas, sin "
                "red (gh, git push/fetch, curl, wget, pip download) ni git diff --exit-code: las puertas corren "
                "antes del commit del paso")
    return None


def run_done(repo, hecho_cuando, plan=None, timeout=TIMEOUT_S):
    """Ejecuta los comandos que demuestran el «Hecho cuando».

    Con `plan` (texto de plan.md) manda su «## Comprobación»; si falta, está vacía o trae un
    comando prohibido, es un fallo del planificador (`fault="planner"`) y no se usa la ficha.
    Sin `plan` (no hubo planificador) se usan los backticks de la ficha, y si no hay ninguno
    la puerta se omite (decide el revisor).
    """
    if plan is not None:
        fault = plan_fault(plan)
        if fault:
            return _planner_fault(fault)
        cmds = plan_commands(plan)
    else:
        cmds = done_commands(hecho_cuando)
        if not cmds:
            return Gate("hecho-cuando", True, "la ficha no cita ningún comando", skipped=True)
    for cmd in cmds:
        code, out = run_cmd(cmd, repo, timeout, shell=True)
        if code != 0:
            return Gate("hecho-cuando", False, f"`{cmd}` sale con {code}\n{trim(out)}")
    return Gate("hecho-cuando", True)


# ---------- integridad tras roles de solo lectura ----------

READ_ONLY_ROLES = {"planner", "reviewer", "summarizer", "plan-reviewer"}
IGNORED_DIR = "runs"  # lo único que puede aparecer en el árbol tras un rol de solo lectura


@dataclass(frozen=True)
class Snapshot:
    branch: str
    head: str
    tree: str = ""  # árbol de git del working tree entero (cambios sin commit y ficheros nuevos incluidos)


def _git_out(repo, *args):
    code, out = run_cmd(["git", *args], repo, 60)
    if code != 0:
        raise GateError(f"git {' '.join(args)} falló: {out}")
    return out


def _worktree_tree(repo):
    """Hash del árbol con el contenido actual del working tree, sin tocar el índice real
    (índice temporal + write-tree). Respeta .gitignore."""
    fd, tmp = tempfile.mkstemp(prefix="mas-index-")
    os.close(fd)
    os.unlink(tmp)  # git crea el índice desde cero
    env = {**os.environ, "GIT_INDEX_FILE": tmp}
    try:
        for args in (["add", "-A"], ["write-tree"]):
            r = subprocess.run(["git", *args], cwd=repo, env=env, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=60)
            if r.returncode != 0:
                raise GateError(f"git {' '.join(args)} falló: {r.stderr.strip()}")
        return r.stdout.strip()
    finally:
        Path(tmp).unlink(missing_ok=True)


def snapshot(repo):
    """Rama, HEAD y contenido del working tree, para comparar tras un rol de solo lectura."""
    return Snapshot(_git_out(repo, "rev-parse", "--abbrev-ref", "HEAD").strip(),
                    _git_out(repo, "rev-parse", "HEAD").strip(), _worktree_tree(repo))


def check_integrity(repo, before, role):
    """Tras planner, reviewer o summarizer: mismo HEAD y rama y el working tree igual que en `before`
    (salvo runs/). Si el árbol ya traía cambios sin commit —el planner vuelve a ejecutarse con el trabajo
    del implementador en el árbol— solo cuenta lo que el rol cambia encima."""
    if role not in READ_ONLY_ROLES:
        return Gate("integridad", True, f"el rol {role} puede escribir", skipped=True)
    now = snapshot(repo)
    problems = []
    if now.branch != before.branch:
        problems.append(f"cambió la rama: {before.branch} -> {now.branch}")
    if now.head != before.head:
        problems.append(f"cambió HEAD: {before.head[:8]} -> {now.head[:8]}")
    if before.tree and now.tree != before.tree:
        diff = _git_out(repo, "diff-tree", "-r", "--name-status", "--no-renames", before.tree, now.tree)
        for line in diff.splitlines():
            status, _, path = line.partition("\t")
            path = path.strip().strip('"').replace("\\", "/")
            if path and not path.startswith(IGNORED_DIR + "/"):
                problems.append(f"árbol modificado: {status.strip()} {path}")
    if problems:
        return Gate("integridad", False, f"el rol {role} tocó el repo:\n" + "\n".join(problems))
    return Gate("integridad", True)


# ---------- diff contra la rama de fase ----------

def _norm(path):
    return path.replace("\\", "/").strip("/").lower()


def protected_touched(paths, protected=PROTECTED, allow=()):
    """Rutas de `paths` que caen dentro de una ruta protegida, salvo las que `allow` permite."""
    prot = [_norm(p) for p in protected]
    ok = [_norm(a) for a in allow]
    hits = []
    for p in paths:
        n = _norm(p)
        if any(n == q or n.startswith(q + "/") for q in prot) and not any(n == a or n.startswith(a + "/") for a in ok):
            hits.append(p)
    return hits


def analyze_diff(diff, protected=PROTECTED, allow=()):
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
    for p in sorted(set(protected_touched(files, protected, allow))):
        problems.append(f"fichero protegido modificado: {p}")
    return problems


def check_diff(repo, base, protected=PROTECTED, timeout=120, allow=()):
    """Compara el árbol de trabajo con el merge-base de `base` (la rama de fase) y HEAD: solo los
    cambios propios del paso, aunque la fase haya avanzado después de crear su rama. Ver `analyze_diff`.

    Marca los ficheros nuevos con `git add -N` para que entren en el diff; no hace commit.
    """
    code, out = run_cmd(["git", "add", "-N", "."], repo, timeout)
    if code != 0:
        raise GateError(f"git add -N falló: {out}")
    code, mb = run_cmd(["git", "merge-base", base, "HEAD"], repo, timeout)
    if code != 0 or not mb.strip():
        raise GateError(f"git merge-base {base} HEAD falló: {mb}")
    code, diff = run_cmd(["git", "-c", "core.quotepath=off", "diff", "--no-color", "-U0", "-M", mb.strip()],
                         repo, timeout)
    if code != 0:
        raise GateError(f"git diff contra {base} falló: {diff}")
    # run_cmd junta stderr; en un diff correcto está vacío salvo avisos de saltos de línea.
    diff = "\n".join(l for l in diff.splitlines() if not l.startswith("warning:"))
    # Renombres: con -M `--- a/x` / `+++ b/y` cubren ambos nombres; los borrados quedan como a/x.
    problems = analyze_diff(diff, protected, allow)
    if problems:
        return Gate("diff", False, "\n".join(problems))
    return Gate("diff", True)

