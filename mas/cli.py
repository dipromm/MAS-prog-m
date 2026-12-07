"""CLI del orquestador: sync | next | status | run | step | pause | resume | telegram-setup | telegram-listen."""
import argparse
import os
import sys
from pathlib import Path

import yaml

from mas import gates, paths, policy, ref, report, telegram, timeline
from mas.channel import ConsoleChannel
from mas.gitops import GitOps
from mas.loop import DONE, Loop, run_with_idle
from mas.runner import Runner
from mas.state import State

ROOT = Path(__file__).resolve().parent.parent
NOT_RUNNABLE = ("failed", "blocked")


class ConfigError(Exception):
    pass


def load_config(path=None):
    path = Path(path) if path else ROOT / "config.yaml"
    if not path.exists():
        return {}
    cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if isinstance(cfg.get("paths"), dict):  # C:\... y /mnt/c/... valen en ambos sistemas
        cfg["paths"] = paths.native_paths(cfg["paths"])
    return cfg


def load_api_key(cfg):
    """MAS_ANTHROPIC_API_KEY del entorno o de .env (el entorno manda); None si no hay."""
    env_file = ROOT / cfg.get("paths", {}).get("env", ".env")
    key = os.environ.get("MAS_ANTHROPIC_API_KEY", "").strip() or \
        telegram.load_env(env_file).get("MAS_ANTHROPIC_API_KEY", "").strip()
    return key or None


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


def load_allow(args, steps):
    """{paso: [rutas protegidas permitidas]} de plan/policy.yaml (`allow_protected`)."""
    f = args.out / "policy.yaml"
    allow = policy.load_allow(f, gates.PROTECTED) if f.exists() else dict(policy.DEFAULT_ALLOW)
    policy.check_ids(allow, {s.id for s in steps})
    policy.check_allow(load_policy(args, steps), allow)
    return allow


def cmd_sync(args):
    steps = load_steps(args)
    policy.write_default(args.out / "policy.yaml")
    load_policy(args, steps)
    load_allow(args, steps)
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
    done = {i for i, s in current.items() if s in ("done", "skipped")}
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


def activate_target_venv(cfg):
    """`paths.target_venv`: el venv del repo objetivo (pytest, ruff, torch...). Va el primero en el PATH, así lo ven
    los hooks, las puertas y las sesiones de claude, y `MAS_TARGET_PYTHON` dice qué python usa mas-check."""
    raw = (cfg.get("paths") or {}).get("target_venv") or ""
    if not raw:
        return
    venv = Path(raw)
    bindir = venv / ("Scripts" if sys.platform == "win32" else "bin")
    exe = bindir / ("python.exe" if sys.platform == "win32" else "python")
    if not exe.exists():
        raise ConfigError(f"paths.target_venv: no encuentro el intérprete en {exe}. Crea el venv del repo objetivo "
                          "(python -m venv <ruta> && <ruta>/bin/pip install -e '.[dev]') o deja la clave vacía.")
    os.environ["PATH"] = f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}"
    os.environ["VIRTUAL_ENV"] = str(venv)
    os.environ["MAS_TARGET_PYTHON"] = str(exe)


def build_loop(args, st, channel):
    """Bucle con la configuración real: Runner de claude, GitOps sobre el repo objetivo y política."""
    cfg = args.cfg
    activate_target_venv(cfg)
    steps = load_steps(args)
    classes = load_policy(args, steps)
    timeline.sync_state(st, steps)
    git, ci = cfg.get("git", {}), cfg.get("ci", {})
    ops = GitOps(Path(cfg["paths"]["target"]), remote=git.get("remote", "origin"),
                 main=git.get("main", "main"), poll_s=ci.get("poll_s", 10),
                 appear_timeout_s=ci.get("appear_timeout_s", 120))
    runner = Runner(cfg, ROOT, on_wait=lambda role, wake: channel.notify(
        f"Límite de uso alcanzado: {role} espera hasta las {wake:%H:%M}."),
        api_key=load_api_key(cfg), credit=st, on_notice=channel.notify)
    loop = Loop(cfg, ROOT, steps, classes, st, runner, ops, channel, allow_protected=load_allow(args, steps))
    channel.attach(loop)
    return loop


def build_channel(args):
    """Canal con el usuario según `channel:` de config.yaml: console (por defecto) o telegram."""
    kind = args.cfg.get("channel", "console")
    if kind == "console":
        return ConsoleChannel()
    if kind == "telegram":
        return telegram.TelegramChannel.from_config(
            args.cfg, ROOT, args.db, reader=report.Reader(args.db, args.cfg, ROOT))
    raise ConfigError(f"canal desconocido en config.yaml: {kind!r} (usa console o telegram)")


def cmd_run(args):
    """Recorre las fases. Con Telegram no termina al acabar el trabajo ni al bloquearse: sigue escuchando
    (resumen diario y comandos) hasta /stop o Ctrl+C."""
    channel = build_channel(args)
    try:
        channel.start()
        with State(args.db) as st:
            loop = build_loop(args, st, channel)
            try:
                outcome = run_with_idle(loop, channel, only_phase=args.phase)
            except KeyboardInterrupt:
                print("Parado.")
                return 0
        stopped = channel.stop_requested()
    finally:
        channel.close()
    print(f"Resultado: {outcome}")
    return 0 if outcome == DONE or stopped else 1


def cmd_step(args):
    channel = build_channel(args)
    try:
        channel.start()
        with State(args.db) as st:
            loop = build_loop(args, st, channel)
            if args.id not in loop.by_id:
                raise timeline.TimelineError(f"el paso {args.id} no existe en el timeline")
            try:
                outcome = loop.run_step(args.id)
            except ValueError as e:
                raise timeline.TimelineError(str(e)) from None
    finally:
        channel.close()
    print(f"Resultado: {outcome}")
    return 0 if outcome == DONE else 1


def cmd_telegram_listen(args):
    """Escucha en Telegram sin ejecutar pasos: sirve para comprobar que `/status` responde."""
    if args.cfg.get("channel", "console") != "telegram":
        raise ConfigError("telegram-listen necesita `channel: telegram` en config.yaml")
    channel = build_channel(args)
    try:
        if not channel.start():
            print("Otro proceso ya está sondeando Telegram: este no escucha. Para el otro y repite.",
                  file=sys.stderr)
            return 1
        with State(args.db) as st:
            build_loop(args, st, channel)  # enlaza /pause, /skip... con el estado; no ejecuta nada
            channel.notify("Piloto escuchando. Prueba /status. Ctrl+C en el PC para salir.")
            print("Escuchando en Telegram (Ctrl+C para salir)...")
            try:
                channel.listen()
            except KeyboardInterrupt:
                print("Parado.")
    finally:
        channel.close()
    return 0


def cmd_telegram_setup(args):
    """Lee getUpdates, muestra el chat ID del último mensaje y lo guarda en .env."""
    env_file = ROOT / args.cfg.get("paths", {}).get("env", ".env")
    token = os.environ.get("TELEGRAM_BOT_TOKEN") or telegram.load_env(env_file).get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise telegram.TelegramError(f"Falta TELEGRAM_BOT_TOKEN en {env_file}: crea el bot con "
                                     "@BotFather y pon el token ahí.")
    api = telegram.Api(token, base=args.cfg.get("telegram", {}).get("api_base", telegram.DEFAULT_BASE))
    telegram.setup_chat_id(api, env_file)
    print("Listo. Con channel: telegram en config.yaml, `python -m mas run` te escribe por ahí.")
    return 0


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
    sub.add_parser("telegram-listen", help="escucha en Telegram sin ejecutar pasos (prueba de /status)"
                   ).set_defaults(fn=cmd_telegram_listen)
    sub.add_parser("telegram-setup", help="guarda en .env el chat ID del último mensaje al bot"
                   ).set_defaults(fn=cmd_telegram_setup)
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
    except (timeline.TimelineError, policy.PolicyError, FileNotFoundError, ConfigError,
            telegram.TelegramError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
