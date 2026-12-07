"""Git del orquestador: ramas phase/<fase> y step/<id>, commits, push, PR y CI.

Reglas duras: nunca se hace commit, push ni checkout de `main`, nunca hay merge a
`main` (ni `--force`) y solo se publican ramas `phase/*` y `step/*`. Cualquier
otra rama lanza `GitOpsError` antes de ejecutar nada. No existe método de merge a main.
"""
import re
import subprocess
import time
from dataclasses import dataclass

MAIN = "main"
PHASE_RE = re.compile(r"^F\d+$")
STEP_RE = re.compile(r"^F\d+-\d+[a-z]?$")
BRANCH_RE = re.compile(r"^(?:phase/F\d+|step/F\d+-\d+[a-z]?)$")
COMMIT_RE = re.compile(
    r"^(?:feat|fix|test|docs|refactor|chore|style|perf|build|ci)(?:\([\w./-]+\))?: \S.*$")


class GitOpsError(RuntimeError):
    pass


@dataclass(frozen=True)
class CIResult:
    ok: bool
    output: str
    missing: bool = False  # no apareció ninguna ejecución (no es lo mismo que fallar)
    workflow_error: bool = False  # la ejecución falló sin llegar a arrancar ningún trabajo: error del propio workflow


def _run(argv, cwd):
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace")


def phase_branch(phase):
    if not PHASE_RE.match(phase):
        raise GitOpsError(f"fase no válida: {phase!r}")
    return f"phase/{phase}"


def step_branch(step_id):
    if not STEP_RE.match(step_id):
        raise GitOpsError(f"paso no válido: {step_id!r}")
    return f"step/{step_id}"


def check_branch(name):
    """Lanza GitOpsError si `name` no es una rama phase/* o step/* (main incluida)."""
    if name == MAIN or not BRANCH_RE.match(name or ""):
        raise GitOpsError(f"rama no permitida: {name!r}; solo phase/<fase> y step/<id> (nunca {MAIN})")
    return name


class GitOps:
    """Operaciones git sobre `repo`. `run(argv, cwd)` es inyectable para los tests de gh."""

    def __init__(self, repo, remote="origin", main=MAIN, run=_run, sleep=time.sleep,
                 poll_s=10, appear_timeout_s=120):
        self.repo, self.remote, self.main = repo, remote, main
        self._run, self._sleep = run, sleep
        self.poll_s, self.appear_timeout_s = poll_s, appear_timeout_s

    # --- base ---
    def _git(self, *args, check=True):
        r = self._run(["git", *args], self.repo)
        if check and r.returncode != 0:
            raise GitOpsError(f"git {' '.join(args)} falló: {(r.stderr or r.stdout).strip()}")
        return r

    def _gh(self, *args, check=True):
        r = self._run(["gh", *args], self.repo)
        if check and r.returncode != 0:
            raise GitOpsError(f"gh {' '.join(args)} falló: {(r.stderr or r.stdout).strip()}")
        return r

    def current_branch(self):
        return self._git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()

    def exists(self, branch):
        return self._git("rev-parse", "--verify", "-q", f"refs/heads/{branch}", check=False).returncode == 0

    def is_clean(self):
        return not self._git("status", "--porcelain").stdout.strip()

    # --- ramas ---
    def _switch(self, branch, start):
        """Cambia a `branch`; si no existe, la crea desde `start` (sin tocar `start`)."""
        check_branch(branch)
        if self.exists(branch):
            self._git("checkout", branch)
        else:
            self._git("checkout", "-b", branch, start)
        return branch

    def fetch(self):
        """`git fetch` del remoto; False si no hay remoto o no responde."""
        return self._git("fetch", "--quiet", self.remote, check=False).returncode == 0

    def base_ref(self):
        """Punto de partida de una fase: `<remoto>/main` tras un fetch; si no, `main` local.

        Así una fase nueva incluye lo ya fusionado sin tocar nunca la rama main local."""
        if self.fetch() and self._git("rev-parse", "--verify", "-q",
                                      f"refs/remotes/{self.remote}/{self.main}", check=False).returncode == 0:
            return f"{self.remote}/{self.main}"
        return self.main

    def start_phase(self, phase):
        """Rama phase/<fase> desde origin/main (main solo se lee como punto de partida)."""
        branch = phase_branch(phase)
        return self._switch(branch, self.base_ref() if not self.exists(branch) else self.main)

    def start_step(self, step_id, phase):
        """Rama step/<id> desde phase/<fase>, que debe existir."""
        base = phase_branch(phase)
        if not self.exists(base):
            raise GitOpsError(f"no existe la rama de fase {base}")
        return self._switch(step_branch(step_id), base)

    def finish_step(self, step_id, phase):
        """Integra step/<id> en phase/<fase> con fast-forward (nunca toca main)."""
        step, base = step_branch(step_id), phase_branch(phase)
        self._git("checkout", base)
        self._git("merge", "--ff-only", step)
        return base

    # --- commit ---
    def commit(self, message):
        """`git add -A` y commit en la rama actual (debe ser step/* o phase/*).

        Mensaje `tipo: resumen` o `tipo(ámbito): resumen`. Devuelve el hash, o None si no hay cambios.
        """
        check_branch(self.current_branch())
        if not COMMIT_RE.match(message.splitlines()[0] if message else ""):
            raise GitOpsError(f"mensaje de commit sin formato `tipo: resumen`: {message!r}")
        self._git("add", "-A")
        if not self._git("status", "--porcelain").stdout.strip():
            return None
        self._git("commit", "-m", message)
        return self._git("rev-parse", "HEAD").stdout.strip()

    # --- push, PR, CI ---
    def push(self, branch):
        """Publica solo phase/* o step/*, sin force."""
        check_branch(branch)
        self._git("push", "-u", self.remote, f"refs/heads/{branch}:refs/heads/{branch}")

    def open_pr(self, phase, title, body=""):
        """PR de phase/<fase> a main (la devuelve si ya existe). No hace merge."""
        head = phase_branch(phase)
        r = self._gh("pr", "view", head, "--json", "url", "--jq", ".url", check=False)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
        r = self._gh("pr", "create", "--base", self.main, "--head", head,
                     "--title", title, "--body", body)
        return r.stdout.strip().splitlines()[-1]

    def diff_stat(self, base):
        """`git diff --stat` del árbol actual contra `base` (resumen para el revisor)."""
        return self._git("diff", "--stat", "--no-color", base).stdout.strip()

    def wait_merged(self, phase, merge_poll_s=60, stop=None):
        """Espera a que el PR de la fase se fusione (lo hace el usuario, nunca el piloto).

        True si se fusionó; False si `stop()` pide parar; GitOpsError si lo cierran sin fusionar."""
        head = phase_branch(phase)
        while True:
            state = self._gh("pr", "view", head, "--json", "state", "--jq", ".state",
                             check=False).stdout.strip()
            if state == "MERGED":
                return True
            if state == "CLOSED":
                raise GitOpsError(f"el PR de {head} se cerró sin fusionar")
            if stop is not None and stop():
                return False
            self._sleep(merge_poll_s)

    def _latest_run(self, branch):
        r = self._gh("run", "list", "--branch", branch, "--limit", "1",
                     "--json", "databaseId", "--jq", ".[0].databaseId", check=False)
        out = r.stdout.strip()
        return out if r.returncode == 0 and out.isdigit() else None

    def wait_ci(self, branch):
        """Espera la CI de la rama con `gh run watch --exit-status`. Devuelve CIResult."""
        check_branch(branch)
        waited = 0
        run_id = self._latest_run(branch)
        while run_id is None:
            if waited >= self.appear_timeout_s:
                return CIResult(False, f"no apareció ninguna ejecución de CI para {branch}", missing=True)
            self._sleep(self.poll_s)
            waited += self.poll_s
            run_id = self._latest_run(branch)
        r = self._gh("run", "watch", run_id, "--exit-status", "--interval", str(self.poll_s),
                     check=False)
        if r.returncode != 0 and self._no_jobs(run_id):
            return CIResult(False, "El workflow de CI no llegó a arrancar ningún trabajo (fallo en 0 s, «workflow "
                                   "file issue»): el error está en el propio fichero de .github/workflows/, no en "
                                   f"los tests. Ejecución {run_id}.", workflow_error=True)
        return CIResult(r.returncode == 0, f"{r.stdout}\n{r.stderr}".strip())

    def _no_jobs(self, run_id):
        """¿La ejecución terminó sin ningún trabajo? Eso es un error del workflow, no un fallo de tests."""
        r = self._gh("run", "view", run_id, "--json", "jobs", "--jq", ".jobs | length", check=False)
        return r.returncode == 0 and r.stdout.strip() == "0"
