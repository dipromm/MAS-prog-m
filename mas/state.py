"""Estado de cada paso en SQLite: estado, intentos y coste."""
import sqlite3
from datetime import datetime
from dataclasses import dataclass
from pathlib import Path

STATUSES = ("pending", "planning", "running", "review", "blocked", "done", "failed", "skipped")
PHASE_STATUSES = ("open", "pr", "ready", "merged")  # abierta, PR creado, CI verde, fusionada

_SCHEMA = """
CREATE TABLE IF NOT EXISTS steps (
    id       TEXT PRIMARY KEY,
    status   TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    cost     REAL NOT NULL DEFAULT 0
)
"""
_PHASES = """
CREATE TABLE IF NOT EXISTS phases (
    id     TEXT PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'open',
    pr_url TEXT NOT NULL DEFAULT ''
)
"""
_SETTINGS = """
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
)
"""
_DECISIONS = """
CREATE TABLE IF NOT EXISTS decisions (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    step   TEXT NOT NULL,
    ts     TEXT NOT NULL,
    source TEXT NOT NULL,
    text   TEXT NOT NULL
)
"""
_HISTORY = """
CREATE TABLE IF NOT EXISTS step_history (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    step     TEXT NOT NULL,
    ts       TEXT NOT NULL,
    attempts INTEGER NOT NULL,
    fixes    INTEGER NOT NULL,
    ci_fails INTEGER NOT NULL,
    reason   TEXT NOT NULL DEFAULT ''
)
"""
# Columnas añadidas después del esquema inicial: se migran al abrir una base antigua.
_EXTRA_COLUMNS = {
    "stage": "TEXT NOT NULL DEFAULT ''",
    "fixes": "INTEGER NOT NULL DEFAULT 0",
    "ci_fails": "INTEGER NOT NULL DEFAULT 0",
    "done_at": "TEXT NOT NULL DEFAULT ''",   # cuándo pasó a done (resumen diario)
}
_COLS = "id, status, attempts, cost, stage, fixes, ci_fails"


@dataclass(frozen=True)
class Step:
    id: str
    status: str
    attempts: int
    cost: float
    stage: str = ""      # etapa del bucle (loop.py) en la que seguir tras un corte
    fixes: int = 0       # rondas de cambios pedidas por el revisor
    ci_fails: int = 0    # fallos de CI


class State:
    def __init__(self, path, now=datetime.now):
        self.now = now
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path)
        self._db.execute(_SCHEMA)
        self._db.execute(_PHASES)
        self._db.execute(_SETTINGS)
        self._db.execute(_DECISIONS)
        self._db.execute(_HISTORY)
        self._db.execute(_HISTORY)
        have = {r[1] for r in self._db.execute("PRAGMA table_info(steps)")}
        for col, decl in _EXTRA_COLUMNS.items():
            if col not in have:
                self._db.execute(f"ALTER TABLE steps ADD COLUMN {col} {decl}")
        self._db.commit()

    def close(self):
        self._db.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def add(self, step_id):
        self._db.execute("INSERT OR IGNORE INTO steps (id) VALUES (?)", (step_id,))
        self._db.commit()

    def get(self, step_id):
        row = self._db.execute(
            f"SELECT {_COLS} FROM steps WHERE id = ?", (step_id,)
        ).fetchone()
        return Step(*row) if row else None

    def all(self):
        rows = self._db.execute(
            f"SELECT {_COLS} FROM steps ORDER BY rowid"
        ).fetchall()
        return [Step(*r) for r in rows]

    def _update(self, step_id, sql, params):
        cur = self._db.execute(sql, (*params, step_id))
        if cur.rowcount == 0:
            raise KeyError(step_id)
        self._db.commit()

    def set_status(self, step_id, status):
        if status not in STATUSES:
            raise ValueError(f"estado inválido: {status}")
        self._update(step_id, "UPDATE steps SET status = ? WHERE id = ?", (status,))
        if status == "done":
            self._update(step_id, "UPDATE steps SET done_at = ? WHERE id = ?",
                         (self.now().isoformat(timespec="seconds"),))

    def done_between(self, start, end):
        """Pasos que pasaron a done en [start, end), por orden de fecha."""
        rows = self._db.execute(
            "SELECT id FROM steps WHERE status = 'done' AND done_at >= ? AND done_at < ? ORDER BY done_at, rowid",
            (start.isoformat(timespec="seconds"), end.isoformat(timespec="seconds"))).fetchall()
        return [r[0] for r in rows]

    # ---------- decisiones tomadas sin preguntar al usuario ----------

    def add_decision(self, step_id, source, text):
        self._db.execute("INSERT INTO decisions (step, ts, source, text) VALUES (?, ?, ?, ?)",
                         (step_id, self.now().isoformat(timespec="seconds"), source, text))
        self._db.commit()

    def replace_decisions(self, step_id, source, texts):
        """Sustituye las decisiones de `source` en el paso (el plan se reescribe y se vuelve a leer)."""
        self._db.execute("DELETE FROM decisions WHERE step = ? AND source = ?", (step_id, source))
        for t in texts:
            self.add_decision(step_id, source, t)
        self._db.commit()

    def decisions_between(self, start, end):
        """[(paso, origen, texto, fecha)] de [start, end), por orden de registro."""
        rows = self._db.execute(
            "SELECT step, source, text, ts FROM decisions WHERE ts >= ? AND ts < ? ORDER BY id",
            (start.isoformat(timespec="seconds"), end.isoformat(timespec="seconds"))).fetchall()
        return [tuple(r) for r in rows]

    def add_attempt(self, step_id):
        self._update(step_id, "UPDATE steps SET attempts = attempts + 1 WHERE id = ?", ())
        return self.get(step_id).attempts

    def add_cost(self, step_id, usd):
        self._update(step_id, "UPDATE steps SET cost = cost + ? WHERE id = ?", (usd,))

    def set_stage(self, step_id, stage):
        self._update(step_id, "UPDATE steps SET stage = ? WHERE id = ?", (stage,))

    def add_fix(self, step_id):
        self._update(step_id, "UPDATE steps SET fixes = fixes + 1 WHERE id = ?", ())
        return self.get(step_id).fixes

    def add_ci_fail(self, step_id):
        self._update(step_id, "UPDATE steps SET ci_fails = ci_fails + 1 WHERE id = ?", ())
        return self.get(step_id).ci_fails

    def reset_counters(self, step_id, reason=""):
        """Intentos, correcciones y fallos de CI a cero (conserva etapa y coste). Lo que había se archiva
        en `step_history` para que los informes no lo pierdan (`reason`: reabierto, retry, otra ronda)."""
        s = self.get(step_id)
        if s is None:
            raise KeyError(step_id)
        if s.attempts or s.fixes or s.ci_fails:
            self._db.execute(
                "INSERT INTO step_history (step, ts, attempts, fixes, ci_fails, reason) VALUES (?, ?, ?, ?, ?, ?)",
                (step_id, self.now().isoformat(timespec="seconds"), s.attempts, s.fixes, s.ci_fails, reason))
        self._update(step_id, "UPDATE steps SET attempts = 0, fixes = 0, ci_fails = 0 WHERE id = ?", ())

    def history(self, step_id):
        """Contadores archivados del paso, por orden: [{attempts, fixes, ci_fails, reason, ts}]."""
        rows = self._db.execute(
            "SELECT attempts, fixes, ci_fails, reason, ts FROM step_history WHERE step = ? ORDER BY id",
            (step_id,)).fetchall()
        return [dict(zip(("attempts", "fixes", "ci_fails", "reason", "ts"), r)) for r in rows]

    def totals(self, step_id):
        """(intentos, rondas de revisión, fallos de CI) de toda la vida del paso: archivo + lo actual."""
        s = self.get(step_id)
        if s is None:
            raise KeyError(step_id)
        a, f, c = self._db.execute(
            "SELECT COALESCE(SUM(attempts), 0), COALESCE(SUM(fixes), 0), COALESCE(SUM(ci_fails), 0) "
            "FROM step_history WHERE step = ?", (step_id,)).fetchone()
        return a + s.attempts, f + s.fixes, c + s.ci_fails

    def phase(self, phase_id):
        """(estado, url del PR) de la fase, o None si el piloto no ha empezado a trabajar en ella."""
        row = self._db.execute("SELECT status, pr_url FROM phases WHERE id = ?", (phase_id,)).fetchone()
        return tuple(row) if row else None

    def set_phase(self, phase_id, status, pr_url=None):
        if status not in PHASE_STATUSES:
            raise ValueError(f"estado de fase inválido: {status}")
        self._db.execute("INSERT OR IGNORE INTO phases (id) VALUES (?)", (phase_id,))
        self._db.execute("UPDATE phases SET status = ?, pr_url = COALESCE(?, pr_url) WHERE id = ?",
                         (status, pr_url, phase_id))
        self._db.commit()

    def get_setting(self, key, default=None):
        row = self._db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row[0] if row else default

    def set_setting(self, key, value):
        self._db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, str(value)))
        self._db.commit()

    def credit_exhausted(self):
        """¿Se agotó el saldo de la API? Mientras sea True el runner no usa la clave (/credit on lo quita)."""
        return self.get_setting("credit_exhausted", "0") == "1"

    def set_credit_exhausted(self, flag):
        self.set_setting("credit_exhausted", "1" if flag else "0")

    def summary(self):
        by_status = {}
        cost = 0.0
        steps = self.all()
        for s in steps:
            by_status[s.status] = by_status.get(s.status, 0) + 1
            cost += s.cost
        return {"steps": len(steps), "by_status": by_status, "cost": cost}
