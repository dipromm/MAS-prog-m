"""CLI del orquestador: por ahora solo `status`."""
import argparse
from pathlib import Path

import yaml

from mas.state import State

ROOT = Path(__file__).resolve().parent.parent


def default_db():
    cfg = ROOT / "config.yaml"
    rel = "runs/state.db"
    if cfg.exists():
        rel = (yaml.safe_load(cfg.read_text(encoding="utf-8")) or {}).get(
            "paths", {}
        ).get("db", rel)
    return ROOT / rel


def cmd_status(args):
    with State(args.db) as st:
        s = st.summary()
        estados = ", ".join(f"{k}: {v}" for k, v in sorted(s["by_status"].items()))
        print(f"{s['steps']} pasos" + (f" ({estados})" if estados else ""))
        print(f"coste total: ${s['cost']:.2f}")
        for step in st.all():
            print(f"  {step.id}  {step.status}  intentos={step.attempts}  ${step.cost:.2f}")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="mas")
    p.add_argument("--db", type=Path, default=None, help="ruta de la base SQLite")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="estado de los pasos").set_defaults(fn=cmd_status)
    args = p.parse_args(argv)
    if args.db is None:
        args.db = default_db()
    return args.fn(args)
