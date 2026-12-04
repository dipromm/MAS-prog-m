"""CLI del orquestador: sync | next | status | run | step | pause | resume."""
import argparse
import sys
from pathlib import Path

import yaml

from mas import policy, ref, timeline
from mas.channel import ConsoleChannel
from mas.gitops import GitOps
from mas.loop import DONE, Loop
from mas.runner import Runner
from mas.state import State

ROOT = Path(__file__).resolve().parent.parent
NOT_RUNNABLE = ("failed", "blocked")


def load_config(path=None):
    path = Path(path) if path else ROOT / "config.yaml"
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def default_db(cfg_path=None):
    rel = load_config(cfg_path).get("paths", {}).get("db", "runs/state.db")
    return ROOT / rel


def runs_dir(cfg):
    return ROOT / cfg.get("paths", {}).get("runs", "runs")


def pause_flag(cfg):
    return runs_dir(cfg) / "pause.flag"


def load_steps(args):
    return timeline.parse((args.plan / "timeline.md").read_text(encoding="utf-8"))


def load_policy(args, steps):
    f = args.out / "policy.yaml"
    mapping = policy.load(f) if f.exists() else policy.default_map()
    policy.check_ids(mapping, {s.id for s in steps})
    return mapping


def cmd_sync(args):
    steps = load_steps(args)
    policy.write_default(args.out / "policy.yaml")
    load_policy(args, steps)
    timeline.write_cards(steps, args.out / "steps")
    docs = ref.split_docs(args.plan, args.out / "ref")
    with State(args.db) as st:
        timeline.sync_state(st, steps)
    print(f"{len(steps)} fichas en {args.out / 'steps'}, {len(docs)} secciones de referencia")
    return 0


def cmd_next(args):
    steps = load_steps(args)
    classes = load_policy(args, steps)
    with State(args.db) as st:
        timeline.sync_state(st, steps)
        current = {s.id: s.status for s in st.all()}
    done = {i for i, s in current.items() if s == "done"}
    skip = {s.id for s in steps
            if policy.class_of(classes, s.id) == "manual" or current[s.id] in NOT_RUNNABLE}
    step = timeline.next_step(steps, done, skip)
    if step is None:
        print("No quedan pasos que el piloto pueda ejecutar.")
        return 0
    cls = policy.class_of(classes, step.id)
    print(f"{step.id}  {step.title}  [{cls}]  {args.out / 'steps' / (step.id + '.md')}")
    return 0


def phase_key(phase):
    return int(phase[1:])


def cmd_status(args):
    if pause_flag(args.cfg).exists():
        print("El piloto está en pausa (`mas resume` para seguir)")
    with State(args.db) as st:
        s = st.summary()
        estados = ", ".join(f"{k}: {v}" for k, v in sorted(s["by_status"].items()))
        print(f"{s['steps']} pasos" + (f" ({estados})" if estados else ""))
        print(f"coste total: ${s['cost']:.2f}")
        steps = st.all()
    if not steps:
        print("(base vacía: `python -m mas sync` carga el timeline)")
        return 0
    phases = {}
    for step in steps:
        phase = step.id.split("-")[0]
        done, total = phases.get(phase, (0, 0))
        phases[phase] = (done + (step.status == "done"), total + 1)
    for phase in sorted(phases, key=phase_key):
        print(f"{phase}  {phases[phase][0]}/{phases[phase][1]}")
    for step in steps:
        if step.status not in ("pending", "done"):
            print(f"  {step.id}  {step.status}  intentos={step.attempts}  ${step.cost:.2f}")
    return 0


def cmd_pause(args):
    flag = pause_flag(args.cfg)
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.write_text("", encoding="utf-8")
    print("Pausa activada: el piloto para al terminar la etapa en curso (`mas resume` la quita).")
    return 0


def cmd_resume(args):
    """Quita la pausa y devuelve a la cola los pasos bloqueados o fallidos (conservan etapa y coste)."""
    pause_flag(args.cfg).unlink(missing_ok=True)
    n = 0
    with State(args.db) as st:
        for s in st.all():
            if s.status in ("blocked", "failed"):
                st.set_status(s.id, "pending")
                st.reset_counters(s.id)
                n += 1
    print(f"Reanudado: {n} pasos de vuelta a la cola.")
    return 0


def build_loop(args, st, channel):
    """Bucle con la configuración real: Runner de claude, GitOps sobre el repo objetivo y política."""
    cfg = args.cfg
    steps = load_steps(args)
    classes = load_policy(args, steps)
    timeline.sync_state(st, steps)
    git, ci = cfg.get("git", {}), cfg.get("ci", {})
    ops = GitOps(Path(cfg["paths"]["target"]), remote=git.get("remote", "origin"),
                 main=git.get("main", "main"), poll_s=ci.get("poll_s", 10),
                 appear_timeout_s=ci.get("appear_timeout_s", 120))
    runner = Runner(cfg, ROOT, on_wait=lambda role, wake: channel.notify(
        f"Límite de uso alcanzado: {role} espera hasta las {wake:%H:%M}."))
    return Loop(cfg, ROOT, steps, classes, st, runner, ops, channel)


def cmd_run(args):
    with State(args.db) as st:
        outcome = build_loop(args, st, ConsoleChannel()).run(only_phase=args.phase)
    print(f"Resultado: {outcome}")
    return 0 if outcome == DONE else 1


def cmd_step(args):
    with State(args.db) as st:
        loop = build_loop(args, st, ConsoleChannel())
        if args.id not in loop.by_id:
            raise timeline.TimelineError(f"el paso {args.id} no existe en el timeline")
        try:
            outcome = loop.run_step(args.id)
        except ValueError as e:
            raise timeline.TimelineError(str(e)) from None
    print(f"Resultado: {outcome}")
    return 0 if outcome == DONE else 1


def build_parser():
    p = argparse.ArgumentParser(prog="mas")
    p.add_argument("--config", type=Path, default=None, help="config.yaml (por defecto el del proyecto)")
    p.add_argument("--db", type=Path, default=None, help="ruta de la base SQLite")
    p.add_argument("--plan", type=Path, default=ROOT / "plan",
                   help="carpeta con timeline.md y los documentos de diseño")
    p.add_argument("--out", type=Path, default=None,
                   help="carpeta de salida (steps/, ref/, policy.yaml); por defecto --plan")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="estado de los pasos").set_defaults(fn=cmd_status)
    sub.add_parser("next", help="siguiente paso que puede ejecutar el piloto").set_defaults(fn=cmd_next)
    sub.add_parser("sync", help="genera fichas, política y referencias, y carga la base"
                   ).set_defaults(fn=cmd_sync)
    run = sub.add_parser("run", help="recorre las fases: pasos, PR y espera del merge")
    run.add_argument("--phase", default=None, help="solo esta fase (p. ej. F1)")
    run.set_defaults(fn=cmd_run)
    step = sub.add_parser("step", help="ejecuta un solo paso (sus dependencias deben estar hechas)")
    step.add_argument("id")
    step.set_defaults(fn=cmd_step)
    sub.add_parser("pause", help="el piloto para al terminar la etapa en curso").set_defaults(fn=cmd_pause)
    sub.add_parser("resume", help="quita la pausa y reencola los pasos bloqueados"
                   ).set_defaults(fn=cmd_resume)
    return p


def finish_args(args):
    args.cfg = load_config(args.config)
    if args.db is None:
        args.db = default_db(args.config)
    if args.out is None:
        args.out = args.plan


def main(argv=None):
    p = build_parser()
    args = p.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # en Windows el defecto sería cp1252
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    finish_args(args)
    try:
        return args.fn(args)
    except (timeline.TimelineError, policy.PolicyError, FileNotFoundError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
