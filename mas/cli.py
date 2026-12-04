"""CLI del orquestador: sync | next | status."""
import argparse
import sys
from pathlib import Path

import yaml

from mas import policy, ref, timeline
from mas.state import State

ROOT = Path(__file__).resolve().parent.parent
NOT_RUNNABLE = ("failed", "blocked")


def default_db():
    cfg = ROOT / "config.yaml"
    rel = "runs/state.db"
    if cfg.exists():
        rel = (yaml.safe_load(cfg.read_text(encoding="utf-8")) or {}).get(
            "paths", {}
        ).get("db", rel)
    return ROOT / rel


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


def main(argv=None):
    p = argparse.ArgumentParser(prog="mas")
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
    args = p.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # en Windows el defecto sería cp1252
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    if args.db is None:
        args.db = default_db()
    if args.out is None:
        args.out = args.plan
    try:
        return args.fn(args)
    except (timeline.TimelineError, policy.PolicyError, FileNotFoundError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
