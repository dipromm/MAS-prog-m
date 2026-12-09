"""Textos de estado, presupuesto y registro (solo lectura): los usan /status, /budget y /log."""
import csv
import re
from datetime import datetime, time, timedelta
from pathlib import Path

from mas.state import State

STEP_RE = re.compile(r"^F\d+-\d+[a-z]?$")
ACTIVE = ("planning", "running", "review")
FINISHED = ("done", "skipped")
LOG_LINES = 10


def _phase(step_id):
    return step_id.split("-")[0]


def _phase_key(phase):
    return int(phase[1:])


def spent_today(ledger, now):
    """Dólares del ledger con fecha de hoy (0 si no hay ledger)."""
    ledger = Path(ledger)
    if not ledger.is_file():
        return 0.0
    today, total = now.date().isoformat(), 0.0
    with open(ledger, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            if str(row.get("timestamp", "")).startswith(today):
                try:
                    total += float(row.get("cost_usd") or 0)
                except ValueError:
                    pass
    return total


def _paths(cfg, root):
    root = Path(root)
    paths = cfg.get("paths", {})
    return root / paths.get("runs", "runs"), root / paths.get("ledger", "ledger.csv")


def _last_outcome(ledger, step_id):
    """`outcome` de la última fila del ledger para el paso ("" si no hay ledger o no trae esa columna)."""
    if not Path(ledger).is_file():
        return ""
    out = ""
    with open(ledger, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            if row.get("step") == step_id:
                out = row.get("outcome") or ""
    return out


def _block_reason(runs, step_id):
    """Último «bloqueado: ...» del log del paso, recortado ("" si no consta)."""
    log = Path(runs) / step_id / "log.md"
    if not log.is_file():
        return ""
    reason = ""
    for line in log.read_text(encoding="utf-8").splitlines():
        if " bloqueado: " in line:
            reason = line.split(" bloqueado: ", 1)[1].strip()
    return reason[:200]


def _idle_reason(runs, ledger, pending, blocked):
    """Por qué no hay paso en curso: pausa, bloqueo (con motivo), límite de uso o nada que lanzar."""
    if (Path(runs) / "pause.flag").exists():
        return "pausado (/resume para seguir)."
    if blocked:
        s = blocked[0]
        reason = _block_reason(runs, s.id)
        return f"{s.id} bloqueado" + (f": {reason}" if reason else "") + " (/retry para reintentar)."
    if pending and _last_outcome(ledger, pending[0].id) == "usage_limit":
        return f"límite de uso de Claude alcanzado; {pending[0].id} espera a que se levante."
    return "no hay nada que lanzar ahora (el piloto no está corriendo o espera dependencias)."


def lifetime(st, step_id):
    """Texto con lo acumulado desde antes de reabrir o reintentar el paso ('' si no hubo nada archivado)."""
    if not st.history(step_id):
        return ""
    a, f, c = st.totals(step_id)
    parts = [f"{a} intento{'s' if a != 1 else ''}", f"{f} ronda{'s' if f != 1 else ''}"]
    if c:
        parts.append(f"{c} fallo{'s' if c != 1 else ''} de CI")
    return " Acumulado: " + " y ".join([", ".join(parts[:-1]), parts[-1]] if len(parts) > 2 else parts) + " en total."


def status_text(st, cfg, root, now=None):
    """Fase, paso en curso, bloqueados y gasto de hoy."""
    now = now or datetime.now()
    runs, ledger = _paths(cfg, root)
    steps = st.all()
    if not steps:
        return "Sin pasos en la base (`python -m mas sync` carga el timeline)."
    lines = []
    if (runs / "pause.flag").exists():
        lines.append("El piloto está en pausa.")
    pending = [s for s in steps if s.status not in FINISHED]
    if not pending:
        lines.append("Todo hecho: no queda nada por ejecutar.")
    else:
        phase = _phase(pending[0].id)
        in_phase = [s for s in steps if _phase(s.id) == phase]
        done = sum(s.status == "done" for s in in_phase)
        skipped_here = sum(s.status == "skipped" for s in in_phase)
        extra = f", {skipped_here} saltado{'s' if skipped_here != 1 else ''}" if skipped_here else ""
        lines.append(f"Fase {phase}: {done}/{len(in_phase)} pasos hechos{extra}.")
        active = [s for s in steps if s.status in ACTIVE]
        blocked = [s for s in steps if s.status in ("blocked", "failed")]
        if active:
            s = active[0]
            why = ""
            if s.stage == "approve":
                why = " Esperando tu OK al plan (botón o «ok»; /revisar para pedir cambios)."
            elif _last_outcome(ledger, s.id) == "usage_limit":
                why = " Esperando a que se levante el límite de uso."
            lines.append(f"Paso en curso: {s.id} ({s.status}, etapa {s.stage or '-'}, "
                         f"intentos {s.attempts}, ${s.cost:.2f}).{why}{lifetime(st, s.id)}")
        else:
            lines.append(f"Ningún paso en curso: {_idle_reason(runs, ledger, pending, blocked)}")
        if blocked:
            lines.append(f"Bloqueados: {', '.join(s.id for s in blocked)}.")
    skipped = [s.id for s in steps if s.status == "skipped"]
    if skipped:
        lines.append(f"Saltados: {', '.join(skipped)}.")
    lines.append(f"Gasto de hoy: ${spent_today(ledger, now):.2f}.")
    if st.credit_exhausted():
        lines.append("Créditos de API agotados: uso la suscripción (/credit on para reactivar la clave).")
    return "\n".join(lines)


def budget_text(st, cfg, root, now=None):
    """Gasto por fase y por paso en curso frente a los presupuestos, más hoy y total."""
    now = now or datetime.now()
    _, ledger = _paths(cfg, root)
    budgets = cfg.get("budgets", {})
    steps = st.all()
    per_phase = {}
    for s in steps:
        per_phase[_phase(s.id)] = per_phase.get(_phase(s.id), 0.0) + s.cost
    lines = []
    for phase in sorted((p for p, c in per_phase.items() if c > 0), key=_phase_key):
        cap = budgets.get("phase_usd")
        lines.append(f"{phase}: ${per_phase[phase]:.2f}" + (f" de ${cap:.2f}" if cap else ""))
    for s in steps:
        if s.status in ACTIVE:
            cap = budgets.get("step_usd")
            lines.append(f"{s.id}: ${s.cost:.2f}" + (f" de ${cap:.2f}" if cap else "") + " (en curso)")
    lines.append(f"Hoy: ${spent_today(ledger, now):.2f}")
    lines.append(f"Total: ${sum(per_phase.values()):.2f}")
    return "\n".join(lines)


def log_text(runs, step_id, n=LOG_LINES):
    """Últimas `n` líneas de runs/<paso>/log.md."""
    if not STEP_RE.match(step_id or ""):
        return f"Paso no válido: {step_id!r}. Uso: /log F3-6"
    f = Path(runs) / step_id / "log.md"
    if not f.is_file():
        return f"No hay registro de {step_id} todavía."
    lines = f.read_text(encoding="utf-8").strip().splitlines()[-n:]
    return "\n".join([f"{step_id} · últimas {len(lines)} líneas:"] + lines)


def _summary_time(cfg):
    raw = str((cfg.get("summary") or {}).get("at", "21:00"))
    m = re.match(r"^(\d{1,2}):(\d{2})$", raw.strip())
    if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
        return time(int(m.group(1)), int(m.group(2)))
    return time(21, 0)


def summary_due(st, cfg, now):
    """¿Toca enviar el resumen del día? Pasada la hora de `summary.at` y una sola vez al día."""
    return now.time() >= _summary_time(cfg) and st.get_setting("summary_sent") != now.date().isoformat()


def daily_summary_text(st, cfg, root, now):
    """Pasos hechos hoy, gasto del día y las decisiones tomadas sin preguntar (una línea cada una)."""
    start = datetime.combine(now.date(), time.min)
    end = start + timedelta(days=1)
    _, ledger = _paths(cfg, root)
    done = st.done_between(start, end)
    decisions = st.decisions_between(start, end)
    lines = [f"Resumen del {now:%d/%m/%Y}"]
    lines.append(f"Pasos hechos ({len(done)}): {', '.join(done)}." if done else "Ningún paso terminado hoy.")
    lines.append(f"Gasto de hoy: ${spent_today(ledger, now):.2f}.")
    if decisions:
        lines.append(f"Decisiones tomadas sin preguntarte ({len(decisions)}):")
        lines += [f"- {step} · {' '.join(text.split())[:200]}" for step, _, text, _ in decisions]
        lines.append("Si alguna no te gusta: /revisar <paso> y tu comentario.")
    else:
        lines.append("Sin decisiones tomadas sin preguntarte.")
    return "\n".join(lines)


def credit_text(st, arg=""):
    """/credit: sin argumento dice cómo está; `on` reactiva la clave de API y `off` fuerza la suscripción."""
    arg = (arg or "").strip().lower()
    if arg == "on":
        st.set_credit_exhausted(False)
        return "Créditos de API reactivados: la próxima sesión usa la clave."
    if arg == "off":
        st.set_credit_exhausted(True)
        return "Clave de API desactivada: sigo con la suscripción (/credit on para reactivarla)."
    if arg:
        return "Uso: /credit [on|off]"
    if st.credit_exhausted():
        return "Créditos de API agotados: uso la suscripción. /credit on para reactivar la clave."
    return "Créditos de API disponibles (si hay clave en .env, se gasta primero)."


class Reader:
    """Lectura del estado para el hilo de sondeo: abre su propia conexión en cada consulta
    (una conexión de SQLite no se comparte entre hilos)."""

    def __init__(self, db_path, cfg, root):
        self.db_path, self.cfg, self.root = db_path, cfg, Path(root)

    def status(self):
        with State(self.db_path) as st:
            return status_text(st, self.cfg, self.root)

    def budget(self):
        with State(self.db_path) as st:
            return budget_text(st, self.cfg, self.root)

    def summary_if_due(self, now=None):
        """Texto del resumen diario si toca (y lo da por enviado); None si no."""
        now = now or datetime.now()
        with State(self.db_path) as st:
            if not summary_due(st, self.cfg, now):
                return None
            st.set_setting("summary_sent", now.date().isoformat())
            return daily_summary_text(st, self.cfg, self.root, now)

    def credit(self, arg=""):
        with State(self.db_path) as st:
            return credit_text(st, arg)

    def log(self, step_id):
        return log_text(_paths(self.cfg, self.root)[0], step_id)
