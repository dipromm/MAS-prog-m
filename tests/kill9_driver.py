"""Proceso que los tests matan con kill -9: ejecuta la fase F1 con el claude falso y gh simulado.

Uso: kill9_driver.py <carpeta de trabajo>. Es idempotente: si la carpeta ya tiene repo y base,
los reutiliza (así se relanza tras el kill). Imprime el resultado del bucle.
"""
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]

import test_loop as T  # noqa: E402
from fake_gh import FakeGh  # noqa: E402
from mas import timeline  # noqa: E402
from mas.gates import Gate  # noqa: E402
from mas.gitops import GitOps  # noqa: E402
from mas.loop import Loop  # noqa: E402
from mas.runner import Runner  # noqa: E402
from mas.state import State  # noqa: E402
import mas.loop  # noqa: E402


def main(work):
    work = Path(work)
    target, remote, root = work / "target", work / "remote.git", work / "mas"
    if not target.exists():
        for d in (target, remote, root / "plugin"):
            d.mkdir(parents=True)
        shutil.copytree(T.ROOT / "plugin" / "roles", root / "plugin" / "roles")
        T.git(remote, "init", "-q", "--bare", "-b", "main")
        T.git(target, "init", "-q", "-b", "main")
        for k, v in (("user.email", "t@t"), ("user.name", "t"), ("core.autocrlf", "false")):
            T.git(target, "config", k, v)
        (target / "pyproject.toml").write_text(T.PYPROJECT, encoding="utf-8", newline="\n")
        T.git(target, "add", "-A")
        T.git(target, "commit", "-q", "-m", "chore: base")
        T.git(target, "remote", "add", "origin", str(remote))
        T.git(target, "push", "-q", "origin", "main")
    mas.loop.gates.check = lambda *a, **k: Gate("mas-check", True)
    cfg = {
        "paths": {"target": str(target), "ledger": "ledger.csv", "plugin": "plugin", "runs": "runs"},
        "models": {"planner": "opus", "implementer": "sonnet", "reviewer": "opus", "summarizer": "haiku"},
        "tools": {r: ["Read"] for r in ("planner", "implementer", "reviewer", "summarizer")},
        "budgets": {"step_usd": 5.0, "phase_usd": 50.0, "max_turns": 40, "max_attempts": 3},
        "runner": {"timeout_s": 300, "max_limit_waits": 1},
        "loop": {"max_fixes": 2, "max_ci_failures": 3, "merge_poll_s": 1},
        "ci": {"enabled": True}, "gates": {"timeout_s": 120, "security": {"gitleaks": False, "cargo_audit": False, "pip_audit": False, "ignored_files": False}},
    }
    gh = FakeGh()
    gh.states = ["OPEN", "MERGED"]
    steps = timeline.parse(T.timeline_text(T.THREE))
    with State(work / "state.db") as st:
        timeline.sync_state(st, steps)
        runner = Runner(cfg, root, claude_cmd=[sys.executable, str(T.FAKE)], sleep=lambda s: None,
                        now=lambda: datetime(2026, 12, 4, 10, 0, 0))
        ops = GitOps(target, run=gh, sleep=lambda s: None, poll_s=1, appear_timeout_s=2)
        channel = T.ScriptChannel()
        loop = Loop(cfg, root, steps, {}, st, runner, ops, channel)
        channel.attach(loop)
        print("RESULT", loop.run(), flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
