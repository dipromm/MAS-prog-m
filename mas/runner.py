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
    "paid_with",
]
CREDIT_PATTERNS = ("Credit balance is too low", "credit balance", "insufficient credit", "out of credits")
CREDIT_NOTICE = "Créditos de API agotados; sigo con la suscripción"
# Caída de red o del servicio: la sesión no llegó a hacer su trabajo, se puede repetir sin culpar al agente.
_NETWORK_RE = re.compile(
    r"ECONNRESET|ECONNREFUSED|ETIMEDOUT|ENOTFOUND|EAI_AGAIN|EPIPE|fetch failed|socket hang up|"
    r"unable to connect|connection (?:error|reset|refused|timed out|closed)|network (?:error|is unreachable)|"
    r"overloaded_error|API Error: 5\d\d", re.I)
_LIMIT_RE = re.compile(r"usage limit|limit reached|hit your limit|rate.?limit", re.I)
_EPOCH_RE = re.compile(r"\|\s*(\d{9,11})\b")
_CLOCK_RE = re.compile(
    r"resets?\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)(?:\s*\(([^)]+)\))?", re.I)


class RunnerError(Exception):
    pass


class RunnerTimeout(RunnerError):
    pass


class RunnerNetworkError(RunnerError):
    """La llamada a claude falló por la red o por el servicio (no por el trabajo del agente)."""


class _CreditOut:
    """Resultado interno de `_once`: la clave de API se quedó sin saldo."""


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
                 on_wait=None, api_key=None, credit=None, on_notice=None):
        """`on_wait(role, hasta)` se llama antes de dormir por el límite de uso.

        `api_key` (MAS_ANTHROPIC_API_KEY) se pasa como ANTHROPIC_API_KEY solo al proceso de claude.
        `credit` guarda en SQLite si el saldo se agotó (State: credit_exhausted/set_credit_exhausted);
        `on_notice(texto)` avisa al usuario del cambio a la suscripción."""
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
        self.api_key, self.credit, self.on_notice = api_key or None, credit, on_notice
        pats = cfg.get("credit", {}).get("exhausted_patterns") or CREDIT_PATTERNS
        self._credit_re = re.compile("|".join(re.escape(p) for p in pats), re.I)
        paths = cfg["paths"]
        self.plugin = self.root / paths.get("plugin", "plugin")
        self.target = Path(paths["target"])
        self.ledger = self.root / paths.get("ledger", "ledger.csv")
        self.runs = self.root / paths.get("runs", "runs")

    def run(self, role, card, step, budget_usd=None, timeout_s=None, allow_protected=()):
        """Ejecuta una sesión del rol con la ficha al final del prompt.

        Devuelve Result. Lanza RunnerTimeout, BudgetExceeded o RunnerError."""
        if role not in self.cfg.get("models", {}) or role not in self.cfg.get("tools", {}):
            raise ValueError(f"rol desconocido: {role}")
        prompt = (self.plugin / "roles" / f"{role}.md").read_text(encoding="utf-8")
        prompt = f"{prompt.rstrip()}\n\n{card}"
        budget = self.cfg["budgets"]["step_usd"] if budget_usd is None else budget_usd
        for waits in range(self.max_waits + 1):
            outcome = self._once(role, prompt, step, budget, timeout_s or self.timeout_s,
                                 key=self._active_key(), allow=allow_protected)
            if isinstance(outcome, _CreditOut):  # misma sesión, ahora con la suscripción
                if self.credit is not None:
                    self.credit.set_credit_exhausted(True)
                if self.on_notice:
                    self.on_notice(CREDIT_NOTICE)
                outcome = self._once(role, prompt, step, budget, timeout_s or self.timeout_s, key=None,
                                     allow=allow_protected)
            if not isinstance(outcome, datetime):
                return outcome
            if waits == self.max_waits:
                break
            wake = outcome + timedelta(seconds=self.margin_s)
            if self.on_wait:
                self.on_wait(role, wake)
            self.sleep(max((wake - self.now()).total_seconds(), 0))
        raise RunnerError("límite de uso: se agotaron las esperas")

    def _active_key(self):
        """La clave de API, salvo que el saldo ya se haya agotado."""
        if self.api_key and not (self.credit is not None and self.credit.credit_exhausted()):
            return self.api_key
        return None

    def _scrub(self, text):
        return text.replace(self.api_key, "***") if self.api_key else text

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

    def _once(self, role, prompt, step, budget, timeout_s, key=None, allow=()):
        model = self.cfg["models"][role]
        started = time.monotonic()
        env = {**os.environ, "MAS_ROLE": role, "MAS_STEP": step, "MAS_RUNS": str(self.runs)}
        env.pop("MAS_ALLOW_PROTECTED", None)
        if allow:  # rutas protegidas que este paso sí puede tocar (las lee el hook protect.py)
            env["MAS_ALLOW_PROTECTED"] = ",".join(allow)
        if self.api_key:  # con clave de MAS manda ella o la suscripción: nunca una ajena del entorno
            env.pop("ANTHROPIC_API_KEY", None)
            if key:
                env["ANTHROPIC_API_KEY"] = key
        paid = "api" if env.get("ANTHROPIC_API_KEY") else "subscription"
        proc = subprocess.Popen(
            [*self.claude_cmd, *self._args(role, budget)], cwd=self.target,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8",
            env=env,
            start_new_session=sys.platform != "win32",
        )
        try:
            out, err = proc.communicate(prompt, timeout=timeout_s)
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            proc.communicate()
            self._log(step, role, model, "timeout", duration_s=time.monotonic() - started, paid_with=paid)
            raise RunnerTimeout(f"{role} en {step}: más de {timeout_s}s") from None
        elapsed = time.monotonic() - started
        try:
            data = json.loads(out)
            if not isinstance(data, dict):
                raise ValueError
        except ValueError:
            if key and proc.returncode != 0 and self._credit_re.search(f"{out}\n{err}"):
                self._log(step, role, model, "credit_exhausted", duration_s=elapsed, paid_with=paid)
                return _CreditOut()
            if _LIMIT_RE.search(f"{out}\n{err}") and proc.returncode != 0:
                self._log(step, role, model, "usage_limit", duration_s=elapsed, paid_with=paid)
                return self._reset_time(f"{out}\n{err}")
            if _NETWORK_RE.search(out + " " + err):
                self._log(step, role, model, "network", duration_s=elapsed, paid_with=paid)
                raise RunnerNetworkError(self._scrub(
                    f"fallo de red (código {proc.returncode}): {(err or out).strip()[:300]}")) from None
            self._log(step, role, model, "error", duration_s=elapsed, paid_with=paid)
            raise RunnerError(self._scrub(
                f"salida sin JSON válido (código {proc.returncode}): {(out or err)[:300]}"
            )) from None
        text = str(data.get("result", ""))
        usage = data.get("usage") or {}
        cost = float(data.get("total_cost_usd") or 0)
        subtype = data.get("subtype", "")
        failed = bool(data.get("is_error")) or proc.returncode != 0
        row = dict(session_id=data.get("session_id", ""), cost=cost, usage=usage,
                   turns=int(data.get("num_turns") or 0), duration_s=elapsed, paid_with=paid)
        if failed and key and self._credit_re.search(text):
            self._log(step, role, model, "credit_exhausted", **row)
            return _CreditOut()
        if failed and _LIMIT_RE.search(text):
            self._log(step, role, model, "usage_limit", **row)
            return self._reset_time(text)
        if failed and _NETWORK_RE.search(text):
            self._log(step, role, model, "network", **row)
            raise RunnerNetworkError(self._scrub(f"fallo de red: {text.strip()[:300]}"))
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
             turns=0, duration_s=0.0, paid_with=""):
        usage = usage or {}
        self._migrate_ledger()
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
                "paid_with": paid_with,
            })

    def _migrate_ledger(self):
        """Un ledger de antes de `paid_with` gana la columna (vacía en las filas viejas)."""
        if not self.ledger.exists():
            return
        with open(self.ledger, encoding="utf-8", newline="") as f:
            rows = list(csv.reader(f))
        if not rows or "paid_with" in rows[0]:
            return
        with open(self.ledger, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow([*rows[0], "paid_with"])
            w.writerows([*r, ""] for r in rows[1:])
