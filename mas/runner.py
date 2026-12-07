"""Lanza `claude -p` por rol, registra uso y coste en ledger.csv y gestiona
timeout, límite de uso (espera al reinicio) y presupuesto."""
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None

LEDGER_FIELDS = [
    "timestamp", "step", "role", "model", "session_id", "outcome", "cost_usd", "turns",
    "duration_s", "input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens",
]
_LIMIT_RE = re.compile(r"usage limit|limit reached|hit your limit|rate.?limit", re.I)
_EPOCH_RE = re.compile(r"\|\s*(\d{9,11})\b")
_CLOCK_RE = re.compile(
    r"resets?\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)(?:\s*\(([^)]+)\))?", re.I)


class RunnerError(Exception):
    pass


class RunnerTimeout(RunnerError):
    pass


class BudgetExceeded(RunnerError):
    def __init__(self, cost, budget):
        super().__init__(f"presupuesto superado: ${cost:.2f} > ${budget:.2f}")
        self.cost, self.budget = cost, budget


@dataclass(frozen=True)
class Result:
    ok: bool
    text: str
    cost: float
    turns: int
    subtype: str
    session_id: str
    usage: dict
    duration_s: float


def parse_reset(text, now):
    """Hora de reinicio del límite de uso (naive, hora local) o None si no se lee."""
    m = _EPOCH_RE.search(text)
    if m:
        return datetime.fromtimestamp(int(m.group(1)))
    m = _CLOCK_RE.search(text)
    if not m:
        return None
    hour = int(m.group(1)) % 12 + (12 if m.group(3).lower() == "pm" else 0)
    minute = int(m.group(2) or 0)
    tz = None
    if m.group(4) and ZoneInfo:
        try:
            tz = ZoneInfo(m.group(4).strip())
        except Exception:
            tz = None
    if tz:
        local_now = now.astimezone().replace(microsecond=0)
        there = local_now.astimezone(tz).replace(hour=hour, minute=minute, second=0)
        if there <= local_now.astimezone(tz):
            there += timedelta(days=1)
        return there.astimezone().replace(tzinfo=None)
    t = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return t if t > now else t + timedelta(days=1)


def _kill_tree(proc):
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    else:
        import signal
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    proc.kill()


class Runner:
    def __init__(self, cfg, root, claude_cmd=None, sleep=time.sleep, now=datetime.now,
                 on_wait=None):
        """`on_wait(role, hasta)` se llama antes de dormir por el límite de uso."""
        self.cfg, self.root = cfg, Path(root)
        rc = cfg.get("runner", {})
        exe = rc.get("claude", "claude")
        if claude_cmd:
            self.claude_cmd = list(claude_cmd)
        elif isinstance(exe, list):  # comando con argumentos, p. ej. [python, tests/fake_claude.py]
            self.claude_cmd = [str(x) for x in exe]
        else:
            self.claude_cmd = [shutil.which(exe) or exe]
        self.timeout_s = rc.get("timeout_s", 1800)
        self.margin_s = rc.get("limit_margin_s", 60)
        self.fallback_s = rc.get("limit_fallback_s", 1800)
        self.max_waits = rc.get("max_limit_waits", 5)
        self.sleep, self.now, self.on_wait = sleep, now, on_wait
        paths = cfg["paths"]
        self.plugin = self.root / paths.get("plugin", "plugin")
        self.target = Path(paths["target"])
        self.ledger = self.root / paths.get("ledger", "ledger.csv")

    def run(self, role, card, step, budget_usd=None, timeout_s=None):
        """Ejecuta una sesión del rol con la ficha al final del prompt.

        Devuelve Result. Lanza RunnerTimeout, BudgetExceeded o RunnerError."""
        if role not in self.cfg.get("models", {}) or role not in self.cfg.get("tools", {}):
            raise ValueError(f"rol desconocido: {role}")
        prompt = (self.plugin / "roles" / f"{role}.md").read_text(encoding="utf-8")
        prompt = f"{prompt.rstrip()}\n\n{card}"
        budget = self.cfg["budgets"]["step_usd"] if budget_usd is None else budget_usd
        for waits in range(self.max_waits + 1):
            outcome = self._once(role, prompt, step, budget, timeout_s or self.timeout_s)
            if not isinstance(outcome, datetime):
                return outcome
            if waits == self.max_waits:
                break
            wake = outcome + timedelta(seconds=self.margin_s)
            if self.on_wait:
                self.on_wait(role, wake)
            self.sleep(max((wake - self.now()).total_seconds(), 0))
        raise RunnerError("límite de uso: se agotaron las esperas")

    def _args(self, role, budget):
        b = self.cfg["budgets"]
        return [
            "-p", "--model", self.cfg["models"][role],
            "--max-turns", str(b["max_turns"]),
            "--output-format", "json",
            "--plugin-dir", str(self.plugin),
            "--settings", str(self.plugin / "settings.json"),
            "--strict-mcp-config",
            "--allowedTools", ",".join(self.cfg["tools"][role]),
            "--max-budget-usd", str(budget),
        ]

    def _once(self, role, prompt, step, budget, timeout_s):
        model = self.cfg["models"][role]
        started = time.monotonic()
        proc = subprocess.Popen(
            [*self.claude_cmd, *self._args(role, budget)], cwd=self.target,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8",
            env={**os.environ, "MAS_ROLE": role, "MAS_STEP": step},
            start_new_session=sys.platform != "win32",
        )
        try:
            out, err = proc.communicate(prompt, timeout=timeout_s)
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            proc.communicate()
            self._log(step, role, model, "timeout", duration_s=time.monotonic() - started)
            raise RunnerTimeout(f"{role} en {step}: más de {timeout_s}s") from None
        elapsed = time.monotonic() - started
        try:
            data = json.loads(out)
            if not isinstance(data, dict):
                raise ValueError
        except ValueError:
            if _LIMIT_RE.search(f"{out}\n{err}") and proc.returncode != 0:
                self._log(step, role, model, "usage_limit", duration_s=elapsed)
                return self._reset_time(f"{out}\n{err}")
            self._log(step, role, model, "error", duration_s=elapsed)
            raise RunnerError(
                f"salida sin JSON válido (código {proc.returncode}): {(out or err)[:300]}"
            ) from None
        text = str(data.get("result", ""))
        usage = data.get("usage") or {}
        cost = float(data.get("total_cost_usd") or 0)
        subtype = data.get("subtype", "")
        failed = bool(data.get("is_error")) or proc.returncode != 0
        row = dict(session_id=data.get("session_id", ""), cost=cost, usage=usage,
                   turns=int(data.get("num_turns") or 0), duration_s=elapsed)
        if failed and _LIMIT_RE.search(text):
            self._log(step, role, model, "usage_limit", **row)
            return self._reset_time(text)
        if subtype == "error_max_budget_usd" or cost > budget:
            self._log(step, role, model, "budget", **row)
            raise BudgetExceeded(cost, budget)
        ok = subtype == "success" and not failed
        self._log(step, role, model, "ok" if ok else (subtype if failed and subtype != "success"
                                                      else "error"), **row)
        return Result(ok, text, cost, row["turns"], subtype, row["session_id"], usage, elapsed)

    def _reset_time(self, text):
        """Momento hasta el que dormir; sin hora legible, ahora + espera por defecto."""
        now = self.now()
        until = parse_reset(text, now)
        if until is None:
            until = now + timedelta(seconds=self.fallback_s - self.margin_s)
        return until

    def _log(self, step, role, model, outcome, session_id="", cost=0.0, usage=None,
             turns=0, duration_s=0.0):
        usage = usage or {}
        new = not self.ledger.exists()
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        with open(self.ledger, "a", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, LEDGER_FIELDS)
            if new:
                w.writeheader()
            w.writerow({
                "timestamp": self.now().isoformat(timespec="seconds"), "step": step,
                "role": role, "model": model, "session_id": session_id, "outcome": outcome,
                "cost_usd": f"{cost:.4f}", "turns": turns, "duration_s": f"{duration_s:.1f}",
                "input_tokens": usage.get("input_tokens", 0),
                "output_tokens": usage.get("output_tokens", 0),
                "cache_read_tokens": usage.get("cache_read_input_tokens", 0),
                "cache_creation_tokens": usage.get("cache_creation_input_tokens", 0),
            })
