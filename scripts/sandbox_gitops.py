"""Prueba real de la parte de git y CI del orquestador contra un repo desechable de GitHub.

Hace, con `mas.gitops.GitOps` (el mismo código que usa el piloto): rama phase/<fase> y step/<paso>,
un commit, push de ambas, espera de la CI con `gh run watch`, y PR de la fase a main. NO hace merge:
ni de la fase ni nada a main. Solo corre sobre un repo cuyo nombre contenga «sandbox».

    python scripts/sandbox_gitops.py --config config.sandbox.yaml
"""
import argparse
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mas.cli import load_config  # noqa: E402
from mas.gitops import GitOps  # noqa: E402


def guard(target):
    """Solo se prueba sobre un repo desechable: su carpeta debe llamarse como un sandbox."""
    if "sandbox" not in Path(target).name.lower():
        raise SystemExit(f"Me niego: {target} no parece un repo sandbox (su nombre no contiene «sandbox»).")


def run(ops, target, phase="F0", step="F0-1", log=print):
    """Fase, paso, push, CI y PR. Devuelve {pr_url, step_ci, phase_ci}."""
    log(f"1. rama phase/{phase} desde origin/main y step/{step} desde la fase")
    ops.start_phase(phase)
    ops.start_step(step, phase)
    note = Path(target) / "sandbox" / f"{step}.txt"
    note.parent.mkdir(exist_ok=True)
    note.write_text(f"prueba de gitops de MAS: {step} ({datetime.now():%Y-%m-%d %H:%M:%S})\n",
                    encoding="utf-8", newline="\n")
    sha = ops.commit(f"feat: {step} prueba de gitops")
    log(f"2. commit {sha[:8]} en step/{step}")
    ops.push(f"step/{step}")
    log(f"3. push de step/{step}; esperando su CI (gh run watch)...")
    step_ci = ops.wait_ci(f"step/{step}")
    log(f"   CI del paso: {'OK' if step_ci.ok else 'FALLA'}")
    ops.finish_step(step, phase)
    ops.push(f"phase/{phase}")
    log(f"4. step/{step} integrado en phase/{phase} (fast-forward) y push de la fase")
    pr_url = ops.open_pr(phase, f"chore: {phase} prueba de gitops",
                         "PR de prueba del orquestador MAS. No fusionar: el repo es desechable.")
    log(f"5. PR de phase/{phase} a main: {pr_url}")
    phase_ci = ops.wait_ci(f"phase/{phase}")
    log(f"   CI de la fase: {'OK' if phase_ci.ok else 'FALLA'}")
    return {"pr_url": pr_url, "step_ci": step_ci, "phase_ci": phase_ci}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--config", type=Path, default=ROOT / "config.sandbox.yaml")
    p.add_argument("--phase", default="F0")
    p.add_argument("--step", default="F0-1")
    args = p.parse_args(argv)
    cfg = load_config(args.config)
    target = Path(cfg["paths"]["target"])
    guard(target)
    git, ci = cfg.get("git", {}), cfg.get("ci", {})
    ops = GitOps(target, remote=git.get("remote", "origin"), main=git.get("main", "main"),
                 poll_s=ci.get("poll_s", 10), appear_timeout_s=ci.get("appear_timeout_s", 120))
    res = run(ops, target, args.phase, args.step)
    print(f"\nPR: {res['pr_url']}")
    for name in ("step_ci", "phase_ci"):
        print(f"{name}: {'OK' if res[name].ok else 'FALLA'}\n{res[name].output[-600:]}")
    return 0 if res["step_ci"].ok and res["phase_ci"].ok else 1


if __name__ == "__main__":
    sys.exit(main())
