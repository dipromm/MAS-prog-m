"""gh simulado para los tests: delega git en el git real y guarda todas las órdenes."""
from types import SimpleNamespace

from mas import gitops


class FakeGh:
    """Delega git en el git real y simula gh; guarda todas las órdenes."""

    def __init__(self, runs=None, watch_code=0, pr_exists=False):
        self.calls, self.runs = [], list(runs or ["4242"])
        self.watch_code, self.pr_exists = watch_code, pr_exists
        self.conclusions = []  # `gh run view`: conclusión de cada consulta (la última se repite); vacío = según watch_code
        self.on_watch = None   # función que se llama al hacer `gh run watch` (p. ej. para empujar un commit nuevo)
        self.job_count = 1  # trabajos de la ejecución: 0 = el workflow no llegó a arrancar (error del propio workflow)
        self.watch_codes = []  # si hay, cada `gh run watch` consume uno (el último se repite)
        self.states = ["OPEN"]

    def __call__(self, argv, cwd):
        self.calls.append(argv)
        if argv[0] == "git":
            return gitops._run(argv, cwd)
        ok = lambda out="": SimpleNamespace(returncode=0, stdout=out, stderr="")  # noqa: E731
        if argv[1:3] == ["pr", "view"] and "state" not in argv:
            return ok("https://x/pr/1") if self.pr_exists else SimpleNamespace(returncode=1, stdout="", stderr="no PR")
        if argv[1:3] == ["pr", "create"]:
            return ok("aviso\nhttps://x/pr/7\n")
        if argv[1:3] == ["run", "list"]:
            run = self.runs.pop(0) if len(self.runs) > 1 else (self.runs[0] if self.runs else "")
            return ok(run)
        if argv[1:3] == ["pr", "view"] and "state" in argv:
            return ok(self.states.pop(0) if len(self.states) > 1 else self.states[0])
        if argv[1:3] == ["run", "view"]:
            if self.conclusions:
                conclusion = self.conclusions.pop(0) if len(self.conclusions) > 1 else self.conclusions[0]
            else:
                conclusion = "success" if self.watch_code == 0 else "failure"
            return ok(f"{conclusion}\t{self.job_count}")
        if argv[1:3] == ["run", "watch"]:
            if self.on_watch:
                self.on_watch()
            code = self.watch_codes.pop(0) if len(self.watch_codes) > 1 else (
                self.watch_codes[0] if self.watch_codes else self.watch_code)
            return SimpleNamespace(returncode=code, stdout="X build", stderr="")
        raise AssertionError(f"gh inesperado: {argv}")
