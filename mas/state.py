"""Estado de cada paso en SQLite: estado, intentos y coste."""
import sqlite3
from dataclasses import dataclass
from pathlib import Path

STATUSES = ("pending", "planning", "running", "review", "blocked", "done", "failed")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS steps (
    id       TEXT PRIMARY KEY,
    status   TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    cost     REAL NOT NULL DEFAULT 0
)
"""


@dataclass(frozen=True)
class Step:
    id: str
    status: str
    attempts: int
    cost: float


class State:
    def __init__(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path)
        self._db.execute(_SCHEMA)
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
            "SELECT id, status, attempts, cost FROM steps WHERE id = ?", (step_id,)
        ).fetchone()
        return Step(*row) if row else None

    def all(self):
        rows = self._db.execute(
            "SELECT id, status, attempts, cost FROM steps ORDER BY rowid"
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

    def add_attempt(self, step_id):
        self._update(step_id, "UPDATE steps SET attempts = attempts + 1 WHERE id = ?", ())
        return self.get(step_id).attempts

    def add_cost(self, step_id, usd):
        self._update(step_id, "UPDATE steps SET cost = cost + ? WHERE id = ?", (usd,))

    def summary(self):
        by_status = {}
        cost = 0.0
        steps = self.all()
        for s in steps:
            by_status[s.status] = by_status.get(s.status, 0) + 1
            cost += s.cost
        return {"steps": len(steps), "by_status": by_status, "cost": cost}
