"""Máquina de estados del paso y de la fase.

Etapas de un paso (la etapa en curso se guarda en la base antes de ejecutarla, así que tras
un corte se repite esa etapa, que es idempotente):

    prepare -> plan -> (approve) -> implement -> gates -> commit -> review -> ci -> finish
                 ^                      ^  |                          |        |
                 |                      +--+ fallo de puertas         |        |
                 +----- plan.md mal ----+  (resume Haiku)             |        |
                                        +-- el revisor pide cambios --+        |
                                        +-- la CI falla -----------------------+

El commit va antes de la revisión para que el repo quede limpio y se pueda comprobar que el
revisor no lo tocó. Al acabar todos los pasos de una fase se abre el PR y se espera a que el
usuario lo fusione; el piloto nunca hace merge a main.
"""
import json
import re
import time
from datetime import datetime
from pathlib import Path

from mas import gates, lessons, policy, questions, security, timeline
from mas.gitops import GitOpsError, phase_branch, step_branch
from mas.runner import BudgetExceeded, RunnerError, RunnerNetworkError, RunnerTimeout

DONE, BLOCKED, PAUSED = "done", "blocked", "paused"
FINISHED = ("done", "skipped")  # un paso saltado cuenta como resuelto para lo que depende de él
NEEDS_OK = ("critical", "training")  # `training`: hoy solo el OK del plan; lanzar y vigilar el entreno no está
STATUS_OF = {"prepare": "planning", "plan": "planning", "approve": "planning", "implement": "running",
             "gates": "running", "commit": "running", "review": "review", "ci": "running",
             "finish": "running"}
SUMMARY_LINES = 200  # últimas líneas de un fallo que se pasan al resumidor
MAX_DECISION_CHARS = 120  # por línea de `## Decisiones tomadas`
QUESTION_RETRIES = 2  # veces que una pregunta mal formada vuelve al agente antes de aplicar la recomendada
_DECISIONS_RE = re.compile(r"^##\s+Decisiones tomadas\s*$", re.M | re.I)
_HEADING_RE = re.compile(r"^##\s", re.M)
_NONE_RE = re.compile(r"^(ninguna|ninguno|n/a|-)\.?$", re.I)
_OPTION_RE = re.compile(r"^([A-Za-z]):\s*(.*)$")
_SEVERE = ("high", "medium")


class _Replan(Exception):
    """/revisar llegó mientras se esperaba al usuario: se cancela la espera y el paso vuelve a `plan`."""


class _Stop(Exception):
    def __init__(self, outcome):
        super().__init__(outcome)
        self.outcome = outcome


def build_card(step, runs_dir, extra=""):
    """Ficha del paso para un rol, con la ruta absoluta de runs/<paso>/ (protect.py bloquea las relativas)."""
    card = f"{timeline.card(step).rstrip()}\n\nDirectorio de trabajo del paso (ruta absoluta): {runs_dir}\n"
    return f"{card}\n{extra.strip()}\n" if extra.strip() else card


def parse_questions(text):
    """(pregunta, [(letra, texto)]) de un questions.md: primera línea y líneas `A: ...`."""
    lines = [l.strip() for l in text.strip().splitlines() if l.strip()]
    question = lines[0] if lines else ""
    options = [(m.group(1).upper(), m.group(2).strip()) for m in map(_OPTION_RE.match, lines[1:]) if m]
    return question, options


def parse_review(text):
    """(aprobado, incidencias) de review.json. ValueError si no cumple el formato del revisor."""
    try:
        data = json.loads(text)
    except ValueError as e:
        raise ValueError(f"review.json no es JSON válido: {e}") from None
    if not isinstance(data, dict) or not isinstance(data.get("approved"), bool) \
            or not isinstance(data.get("issues", []), list) \
            or not all(isinstance(i, dict) for i in data.get("issues", [])):
        raise ValueError('review.json debe ser {"approved": bool, "issues": [{severity, file, message}]}')
    issues = data.get("issues", [])
    severe = any(i.get("severity") in _SEVERE for i in issues)
    return data["approved"] and not severe, issues


PLAN_REVIEW_POINTS, PLAN_REVIEW_CHARS = 5, 120  # puntos del revisor de planes y su largo máximo
_VERDICTS = ("aprobar", "revisar")


def parse_plan_review(text):
    """{verdict, points, suggested} de plan_review.json. ValueError si no cumple el formato del revisor de planes."""
    try:
        data = json.loads(text)
    except ValueError as e:
        raise ValueError(f"plan_review.json no es JSON válido: {e}") from None
    if not isinstance(data, dict) or data.get("verdict") not in _VERDICTS:
        raise ValueError('plan_review.json debe ser {"verdict": "aprobar"|"revisar", "points": [...], "suggested": ""}')
    points, suggested = data.get("points", []), data.get("suggested", "")
    if not isinstance(points, list) or not all(isinstance(p, str) for p in points):
        raise ValueError("`points` de plan_review.json debe ser una lista de textos")
    if len(points) > PLAN_REVIEW_POINTS or any(len(p) > PLAN_REVIEW_CHARS for p in points):
        raise ValueError(f"`points`: como máximo {PLAN_REVIEW_POINTS} puntos de {PLAN_REVIEW_CHARS} caracteres")
    if not isinstance(suggested, str):
        raise ValueError("`suggested` de plan_review.json debe ser un texto")
    return {"verdict": data["verdict"], "points": points, "suggested": suggested.strip()}


def _read(path):
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def decisions_section(plan):
    """Texto de `## Decisiones tomadas` de un plan.md, o None si no tiene la sección."""
    m = _DECISIONS_RE.search(plan)
    if not m:
        return None
    rest = plan[m.end():]
    nxt = _HEADING_RE.search(rest)
    return (rest[:nxt.start()] if nxt else rest).strip()


def decisions_of(plan):
    """Una línea por decisión (las viñetas de la sección); `- Ninguna.` no cuenta."""
    body = decisions_section(plan) or ""
    out = []
    for line in body.splitlines():
        m = re.match(r"^\s*(?:[-*]|\d+[.)])\s+(.*\S)\s*$", line)
        if m and not _NONE_RE.match(m.group(1).strip()):
            out.append(" ".join(m.group(1).split()))
    return out


class Loop:
    def __init__(self, cfg, root, steps, classes, state, runner, ops, channel, allow_protected=None,
                 sleep=time.sleep):
        self.cfg, self.root, self.steps, self.classes = cfg, Path(root), steps, classes
        self.sleep = sleep  # espera entre reintentos por red o sesión colgada
        rc = cfg.get("runner", {})
        self.transient_retries = rc.get("transient_retries", 3)
        self.retry_wait_s = rc.get("retry_wait_s", 60)  # crece al doble en cada reintento
        self.allow = {k: list(v) for k, v in (allow_protected or {}).items()}  # rutas protegidas permitidas por paso
        self.state, self.runner, self.ops, self.channel = state, runner, ops, channel
        self.by_id = {s.id: s for s in steps}
        lc = cfg.get("loop", {})
        self.max_fixes = lc.get("max_fixes", 2)
        self.extra_fixes = lc.get("extra_fixes", 2)
        self.default_after_min = cfg.get("questions", {}).get("default_after_min", 30)
        self.max_ci_failures = lc.get("max_ci_failures", 3)
        self.merge_poll_s = lc.get("merge_poll_s", 60)
        self.max_attempts = cfg["budgets"].get("max_attempts", 3)
        self.step_usd = cfg["budgets"]["step_usd"]
        self.phase_usd = cfg["budgets"].get("phase_usd")
        self.runs = self.root / cfg["paths"].get("runs", "runs")
        self.target = Path(cfg["paths"]["target"])
        self.ci_enabled = cfg.get("ci", {}).get("enabled", True)
        self.ci_per_step = cfg.get("ci", {}).get("per_step", False)  # False: la CI solo se espera en el PR de fase
        self.gate_timeout = cfg.get("gates", {}).get("timeout_s", gates.TIMEOUT_S)
        self.security = security.settings(cfg)
        self.lessons_path = self.root / cfg["paths"].get("lessons", "plan/lecciones.md")
        self.pause_flag = self.runs / "pause.flag"
        self.audit_baseline = self.runs / "_baseline" / "pip-audit.json"  # auditoría de main al abrir la fase
        self._reopened = set()  # pasos reabiertos con /revisar mientras esperaban el OK del plan

    # ---------- utilidades ----------

    def paused(self):
        return self.pause_flag.exists()

    def _halt(self):
        """¿Hay que parar entre etapas? Pausa (/pause) o /stop del canal."""
        return self.paused() or bool(getattr(self.channel, "stop_requested", lambda: False)())

    def runs_dir(self, step):
        return (self.runs / step.id).resolve()

    def _cls(self, step):
        return policy.effective_class(self.classes, self.allow, step.id)

    def _status(self, step_id):
        return self.state.get(step_id).status

    def _note(self, step, text):
        """Una línea en runs/<paso>/log.md: lo que lee /log desde el móvil."""
        d = self.runs_dir(step)
        d.mkdir(parents=True, exist_ok=True)
        line = " ".join(str(text).split())[:300]
        with open(d / "log.md", "a", encoding="utf-8", newline="\n") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M} {line}\n")

    def _block(self, step, reason):
        """Para el paso (queda `blocked` en la etapa en que estaba), avisa y corta el bucle."""
        self._note(step, f"bloqueado: {reason}")
        self.state.set_status(step.id, "blocked")
        self.channel.notify(f"{step.id} · {step.title}: bloqueado. {reason}")
        raise _Stop(BLOCKED)

    def _fail(self, step, stage, reason, feedback_file="feedback.md"):
        """Intento fallido: lo cuenta, deja el motivo para el siguiente y vuelve a `stage`."""
        attempts = self.state.add_attempt(step.id)
        self._note(step, f"intento fallido {attempts}/{self.max_attempts} en {stage}: {reason}")
        if attempts >= self.max_attempts:
            self._block(step, f"{reason} (agotados {attempts} intentos)")
        (self.runs_dir(step) / feedback_file).write_text(reason + "\n", encoding="utf-8", newline="\n")
        return stage

    def _extra(self, step, *files):
        d = self.runs_dir(step)
        parts = []
        if step.id in self.allow:
            parts.append("## Rutas protegidas que SÍ se pueden tocar en este paso (y solo estas)\n"
                         + "\n".join(f"- {p}" for p in self.allow[step.id]))
        for name, title in files:
            text = _read(d / name).strip()
            if text:
                parts.append(f"## {title}\n{text}")
        return "\n\n".join(parts)

    def _call(self, role, card, step):
        """Sesión de un rol. (Result, None) o (None, error) si falló de forma reintentable."""
        remaining = self.step_usd - self.state.get(step.id).cost
        if remaining <= 0:
            self._block(step, f"presupuesto del paso agotado (${self.step_usd:.2f})")
        extra = {"allow_protected": self.allow[step.id]} if role == "implementer" and step.id in self.allow else {}
        retries = 0
        while True:
            try:
                res = self.runner.run(role, card, step.id, budget_usd=remaining, **extra)
                break
            except BudgetExceeded as e:
                self.state.add_cost(step.id, e.cost)
                self._block(step, f"presupuesto superado en {role}: {e}")
            except (RunnerTimeout, RunnerNetworkError) as e:
                # Sin red o sin respuesta: se repite la etapa sin contar intento, con espera creciente.
                kind = "sin respuesta" if isinstance(e, RunnerTimeout) else "fallo de red"
                if retries >= self.transient_retries:
                    self._block(step, f"{role}: {kind} tras {retries} reintentos ({e}). Revisa la conexión y usa /retry")
                wait = self.retry_wait_s * 2 ** retries
                retries += 1
                self._note(step, f"{role}: {kind} ({e}); reintento {retries}/{self.transient_retries} en {wait} s, "
                                 "no cuenta como intento")
                self.sleep(wait)
            except RunnerError as e:
                return None, f"{role}: {e}"
        self.state.add_cost(step.id, res.cost)
        if not res.ok:
            return None, f"{role} no terminó ({res.subtype or 'sin resultado'}): {res.text[:200]}"
        return res, None

    def _summarize(self, step, text):
        tail = "\n".join(text.strip().splitlines()[-SUMMARY_LINES:])
        res, _ = self._call("summarizer", tail, step)
        return res.text.strip() if res and res.text.strip() else gates.trim(tail)

    def _default_after(self, step):
        """Minutos hasta aplicar la recomendada; None (espera sin límite) en critical y training."""
        return None if self._cls(step) in NEEDS_OK else self.default_after_min

    def _decide(self, step, q):
        """Pregunta `q` por el canal. Devuelve (respuesta, texto de la respuesta); bloquea si pausa."""
        self._reopened.discard(step.id)
        answer, source = self.channel.decide(step.id, q, self._default_after(step))
        if step.id in self._reopened:  # /revisar durante la espera: la pregunta ya no vale
            self._reopened.discard(step.id)
            self._note(step, f"pregunta cancelada por /revisar: {q.title}")
            raise _Replan()
        if answer is None:
            self._block(step, f"pausado a petición tuya: {q.title}")
        opt = None if source == "text" else q.option(answer)
        reply = f"{opt.key}: {opt.text} — {opt.consequence}" if opt else f"(texto libre) {answer}"
        if source == "default":
            line = f"Sin respuesta en {self.default_after_min} min: se aplicó la recomendada de «{q.title}»: {reply}"
            self._note(step, line)
            self.state.add_decision(step.id, "loop", line)
        else:
            self._note(step, f"respuesta del usuario: {reply}")
        return answer, reply

    def _ask(self, step, stage_hint):
        """Pasa a la persona el questions.md que dejó un rol, ya validado. Si el formato falla, la
        pregunta vuelve al agente; si el usuario pausa, bloquea."""
        d = self.runs_dir(step)
        text = _read(d / "questions.md")
        try:
            q = questions.parse(text)
        except questions.QuestionError as e:
            return self._bad_question(step, text, e.errors)
        self.state.set_setting(f"qretry:{step.id}", 0)
        (d / "question_errors.md").unlink(missing_ok=True)
        _, reply = self._decide(step, q)
        (d / "questions.md").replace(d / "questions.answered.md")
        with open(d / "answer.md", "a", encoding="utf-8", newline="\n") as f:
            f.write(f"Pregunta: {q.title}. {q.problem}\nRespuesta: {reply}\n\n")

    def _bad_question(self, step, text, errors):
        d = self.runs_dir(step)
        key = f"qretry:{step.id}"
        tries = int(self.state.get_setting(key, 0))
        (d / "questions.md").replace(d / "questions.invalid.md")
        self._note(step, f"pregunta con formato inválido ({tries + 1}): " + "; ".join(errors))
        if tries < QUESTION_RETRIES:
            self.state.set_setting(key, tries + 1)
            (d / "question_errors.md").write_text(
                "Tu questions.md anterior no es válida y no se ha enviado:\n" + "\n".join(f"- {e}" for e in errors)
                + "\nEscríbela de nuevo con el formato exacto de la skill step-protocol (YAML con titulo, problema, "
                  "por_que_importa, motivo_para_preguntar, recomendada, opciones y detalles).\n",
                encoding="utf-8", newline="\n")
            return
        self.state.set_setting(key, 0)
        (d / "question_errors.md").unlink(missing_ok=True)
        rec = questions.recommended_option(text)
        if not rec:
            self._block(step, "el agente no supo formular la pregunta (formato inválido tras "
                              f"{QUESTION_RETRIES} intentos) y no dio una opción recomendada válida; "
                              "mira questions.invalid.md")
        line = f"Pregunta inválida tras {QUESTION_RETRIES} intentos: se aplicó la recomendada ({rec[0]}: {rec[1]})"
        self._note(step, line)
        self.state.add_decision(step.id, "loop", line)
        self.channel.notify(f"{step.id}: una pregunta del agente no cumplía el formato; apliqué la recomendada: {rec[1]}.")
        with open(d / "answer.md", "a", encoding="utf-8", newline="\n") as f:
            f.write(f"Pregunta mal formada; se aplicó la recomendada.\nRespuesta: {rec[0]}: {rec[1]}\n\n")

    def _ensure_branch(self, step):
        branch = step_branch(step.id)
        if self.ops.current_branch() == branch:
            if self.ops.is_clean():  # al reanudar: si la fase avanzó, se pone al día la rama del paso
                self.ops.start_step(step.id, step.phase)
            return
        if not self.ops.is_clean():
            self._block(step, "el repo tiene cambios sin commit y hay que cambiar de rama")
        self.ops.start_phase(step.phase)
        self.ops.start_step(step.id, step.phase)

    # ---------- control (lo usa el canal: /pause, /resume, /skip, /retry) ----------

    def request_pause(self):
        self.pause_flag.parent.mkdir(parents=True, exist_ok=True)
        self.pause_flag.write_text("", encoding="utf-8")
        return "Pausa activada: el piloto para al terminar la etapa en curso."

    def request_resume(self):
        self.pause_flag.unlink(missing_ok=True)
        return "Pausa quitada: el piloto sigue."

    def step_status(self, step_id):
        return self._status(step_id) if step_id in self.by_id else None

    def dependents(self, step_id):
        """Pasos que dependen de `step_id`, directa o indirectamente, en el orden del timeline."""
        if step_id not in self.by_id:
            return []
        found, changed = {step_id}, True
        while changed:
            changed = False
            for s in self.steps:
                if s.id not in found and any(d in found for d in s.depende):
                    found.add(s.id)
                    changed = True
        return [s.id for s in self.steps if s.id in found and s.id != step_id]

    def skip(self, step_id):
        """Marca el paso como `skipped` (no `done`) sin ejecutarlo: lo que depende de él podrá
        empezar y el PR de la fase lo listará como saltado. El canal pide confirmación antes."""
        if step_id not in self.by_id:
            return f"El paso {step_id} no existe."
        status = self._status(step_id)
        if status == "done":
            return f"{step_id} ya estaba hecho."
        if status == "skipped":
            return f"{step_id} ya estaba saltado."
        self.state.set_status(step_id, "skipped")
        self.state.set_stage(step_id, "")
        self._note(self.by_id[step_id], "saltado por el usuario")
        deps = self.dependents(step_id)
        tail = f" Siguen adelante sin él: {', '.join(deps)}." if deps else ""
        return f"{step_id} saltado (marcado como saltado, no como hecho).{tail}"

    def reopen(self, step_id, comment):
        """/revisar: reabre un paso (hecho o no) para planificarlo de nuevo con el comentario del usuario."""
        if step_id not in self.by_id:
            return f"El paso {step_id} no existe."
        comment = " ".join((comment or "").split())
        if not comment:
            return f"Falta el comentario: /revisar {step_id} lo que no te gusta."
        step = self.by_id[step_id]
        phase = self.state.phase(step.phase)
        if phase and phase[0] == "merged":
            return (f"La fase {step.phase} ya está fusionada: {step_id} no se puede reabrir. "
                    "Crea un paso nuevo con el cambio.")
        d = self.runs_dir(step)
        d.mkdir(parents=True, exist_ok=True)
        for name in ("plan.md", "feedback.md", "review.json", "questions.md", "plan_review.json"):
            (d / name).unlink(missing_ok=True)
        (d / "plan_feedback.md").write_text(
            f"El usuario ha revisado las decisiones tomadas en este paso y pide cambios: {comment}\n",
            encoding="utf-8", newline="\n")
        self.state.set_status(step_id, "pending")
        self.state.set_stage(step_id, "plan")
        self.state.set_setting(f"planrev:{step_id}", 0)
        self.state.reset_counters(step_id, "reabierto")
        self._reopened.add(step_id)
        self._note(step, f"reabierto por el usuario: {comment}")
        self.state.add_decision(step_id, "usuario", f"Reabierto por el usuario: {comment}"[:300])
        return f"{step_id} reabierto: vuelve a planificar con tu comentario."

    def was_reopened(self, step_id):
        """¿Se reabrió el paso con /revisar desde que empezó la etapa approve? El canal lo usa para dejar de esperar el OK."""
        return step_id in self._reopened

    def retry(self, step_id=None):
        """Devuelve a la cola los pasos bloqueados o fallidos (conservan etapa y coste)."""
        if step_id is not None:
            if step_id not in self.by_id:
                return f"El paso {step_id} no existe."
            if self._status(step_id) not in ("blocked", "failed"):
                return f"{step_id} no está bloqueado."
            ids = [step_id]
        else:
            ids = [s.id for s in self.steps if self._status(s.id) in ("blocked", "failed")]
            if not ids:
                return "No hay pasos bloqueados."
        for i in ids:
            self.state.set_status(i, "pending")
            self.state.reset_counters(i, "retry")
        plural = "s" if len(ids) != 1 else ""
        return f"{len(ids)} paso{plural} reencolado{plural}: " + ", ".join(ids) + "."

    # ---------- un paso ----------

    def run_step(self, step_id):
        """Ejecuta (o reanuda) un paso. Devuelve "done", "blocked" o "paused"."""
        step = self.by_id[step_id]
        unmet = [d for d in step.depende if self._status(d) not in FINISHED]
        if self._status(step_id) in FINISHED:
            return DONE
        if unmet:
            raise ValueError(f"{step_id} depende de pasos sin hacer: {', '.join(unmet)}")
        if self._status(step_id) in ("blocked", "failed"):
            return BLOCKED
        try:
            self._ensure_branch(step)
            stage = self.state.get(step_id).stage or "prepare"
            while True:
                self.channel.pump()  # órdenes del móvil (/pause, /skip...) entre etapas
                if self._halt():
                    return PAUSED
                if self._status(step_id) in FINISHED:  # /skip lo dio por resuelto
                    return DONE
                self.state.set_stage(step_id, stage)
                self.state.set_status(step_id, STATUS_OF[stage])
                self._note(step, f"etapa {stage}")
                try:
                    stage = getattr(self, f"_stage_{stage}")(step)
                except _Replan:  # reopen() ya dejó plan_feedback.md y la etapa en plan
                    stage = "plan"
                if stage == DONE:
                    self.state.set_status(step_id, "done")
                    self.state.set_stage(step_id, "")
                    self._note(step, "hecho")
                    return DONE
        except _Stop as stop:
            return stop.outcome
        except (GitOpsError, gates.GateError) as e:
            self.state.set_status(step_id, "blocked")
            self.channel.notify(f"{step_id} · {step.title}: bloqueado por un error de git o de las puertas: {e}")
            return BLOCKED

    def _stage_prepare(self, step):
        self.runs_dir(step).mkdir(parents=True, exist_ok=True)
        return "plan"

    def _plan_problem(self, step):
        plan = self.runs_dir(step) / "plan.md"
        if not plan.is_file():
            return "el planificador no escribió plan.md ni questions.md"
        text = _read(plan)
        fault = gates.plan_fault(text)
        if fault is None and decisions_section(text) is None:
            return "plan.md no tiene la sección `## Decisiones tomadas` (pon `- Ninguna.` si no tomaste ninguna)"
        if fault is None:
            long = [d for d in decisions_of(text) if len(d) > MAX_DECISION_CHARS]
            if long:
                return (f"una línea de `## Decisiones tomadas` tiene {len(long[0])} caracteres (máximo "
                        f"{MAX_DECISION_CHARS}): «{long[0][:50]}…». Acórtala.")
        return fault

    def _record_decisions(self, step):
        """Guarda las decisiones del plan.md (las del planificador y las que añada el implementador)."""
        self.state.replace_decisions(step.id, "planner", decisions_of(_read(self.runs_dir(step) / "plan.md")))

    def _plan_review_file(self, step):
        return self.runs_dir(step) / "plan_review.json"

    def _plan_review(self, step):
        """Veredicto del revisor de planes sobre el plan.md actual (rol de solo lectura, opus), o None si no
        pudo darlo: el usuario es la última palabra, así que un fallo aquí no bloquea el paso."""
        d, out = self.runs_dir(step), self._plan_review_file(step)
        if out.is_file():  # pasada anterior (corte tras revisar): se reutiliza
            try:
                return parse_plan_review(_read(out))
            except ValueError:
                out.unlink(missing_ok=True)
        before = gates.snapshot(self.target)
        sections = _read(self.root / self.cfg["paths"].get("plugin", "plugin") / "roles" / "planner.md")
        m = re.search(r"^## Restricciones del sistema\s*$(.*?)(?=^## |\Z)", sections, re.M | re.S)
        extra = self._extra(step)
        extra += f"\n\n## Plan a revisar (runs/{step.id}/plan.md)\n{_read(d / 'plan.md').strip()}"
        extra += "\n\n## Restricciones del sistema que el planner debía cumplir\n" + (m.group(1).strip() if m else "")
        _, err = self._call("plan-reviewer", build_card(step, d, extra), step)
        integrity = gates.check_integrity(self.target, before, "plan-reviewer")
        if not integrity.ok:
            self._block(step, integrity.output)
        if err:
            self._note(step, f"revisor de plan sin veredicto: {err}")
            return None
        try:
            review = parse_plan_review(_read(out))
        except ValueError as e:
            out.unlink(missing_ok=True)
            self._note(step, f"revisor de plan sin veredicto: {e}")
            return None
        self._note(step, f"revisor de plan: {review['verdict']}: " + "; ".join(review["points"]))
        return review

    def _after_plan(self, step):
        self._record_decisions(step)
        if self._cls(step) not in NEEDS_OK:
            return "implement"
        review = self._plan_review(step)
        key = f"planrev:{step.id}"
        if review and review["verdict"] == "revisar" and int(self.state.get_setting(key, 0)) < 1:
            # el revisor pide cambios: el planner replanifica solo, una vez, con lo sugerido
            self.state.set_setting(key, 1)
            d = self.runs_dir(step)
            what = review["suggested"] or "; ".join(review["points"]) or "revisa el plan"
            (d / "plan_feedback.md").write_text(
                "El revisor de planes pide cambios antes de enseñar el plan al usuario: "
                + what + "\n" + "".join(f"- {p}\n" for p in review["points"]), encoding="utf-8", newline="\n")
            self._note(step, f"el revisor de plan pide cambios: se replanifica una vez: {what}")
            self.state.add_decision(step.id, "loop", f"El revisor de plan pidió cambios y se replanificó: {what}"[:300])
            (d / "plan.md").unlink(missing_ok=True)
            self._plan_review_file(step).unlink(missing_ok=True)
            return "plan"
        return "approve"

    def _stage_plan(self, step):
        d = self.runs_dir(step)
        if (d / "questions.md").is_file():
            self._ask(step, "planificador")
            return "plan"
        if self._plan_problem(step) is None:  # plan válido de una pasada anterior (corte tras planificar)
            return self._after_plan(step)
        (d / "plan.md").unlink(missing_ok=True)
        self._plan_review_file(step).unlink(missing_ok=True)  # el veredicto era de otro plan
        before = gates.snapshot(self.target)
        extra = self._extra(
            step, ("answer.md", "Respuestas del usuario"),
            ("question_errors.md", "Tu pregunta anterior no es válida"),
            ("plan_feedback.md", "Por qué se rechazó el plan anterior"))
        learned = lessons.body(self.lessons_path)
        if learned:
            extra += "\n\n## Lecciones de fases anteriores (qué costó intentos o rondas; no lo repitas)\n" + learned
        card = build_card(step, d, extra)
        _, err = self._call("planner", card, step)
        if err:
            return self._fail(step, "plan", err, "plan_feedback.md")
        integrity = gates.check_integrity(self.target, before, "planner")
        if not integrity.ok:
            self._block(step, integrity.output)
        if (d / "questions.md").is_file():
            self._ask(step, "planificador")
            return "plan"
        problem = self._plan_problem(step)
        if problem:
            (d / "plan.md").unlink(missing_ok=True)
            return self._fail(step, "plan", problem, "plan_feedback.md")
        (d / "plan_feedback.md").unlink(missing_ok=True)
        return self._after_plan(step)

    def _stage_approve(self, step):
        self._reopened.discard(step.id)
        review = None
        if self._plan_review_file(step).is_file():
            try:
                review = parse_plan_review(_read(self._plan_review_file(step)))
            except ValueError:
                review = None
        ok = self.channel.approve(step.id, _read(self.runs_dir(step) / "plan.md"), review)
        if isinstance(ok, tuple) and ok[0] == "revise":  # «Revisar con lo sugerido» / «con mi texto»
            text = ok[1] or (review or {}).get("suggested") or "revisa el plan"
            self.reopen(step.id, text)
            self._reopened.discard(step.id)
            return "plan"
        if step.id in self._reopened:  # /revisar durante la espera: el plan ya no vale, se replanifica y se pide OK de nuevo
            self._reopened.discard(step.id)
            return "plan"
        if not ok:
            self._block(step, "el plan no recibió tu OK")
        return "implement"

    def _stage_implement(self, step):
        d = self.runs_dir(step)
        if (d / "questions.md").is_file():
            self._ask(step, "implementador")
            return "implement"
        before = d / "ignored_before.txt"  # base de la puerta de ignorados: antes de la primera implementación
        if self.security["ignored_files"] and not before.is_file():
            before.write_text("\n".join(sorted(security.ignored_files(self.target))), encoding="utf-8")
        card = build_card(step, d, self._extra(
            step, ("answer.md", "Respuestas del usuario"),
            ("question_errors.md", "Tu pregunta anterior no es válida"),
            ("feedback.md", "A corregir (revisor, puertas o CI)")))
        _, err = self._call("implementer", card, step)
        if err:
            return self._fail(step, "implement", err)
        if (d / "questions.md").is_file():
            self._ask(step, "implementador")
            return "implement"
        (d / "feedback.md").unlink(missing_ok=True)
        return "gates"

    def _stage_gates(self, step):
        d = self.runs_dir(step)
        t = self.gate_timeout
        results = [gates.check_diff(self.target, phase_branch(step.phase), timeout=min(t, 120),
                                    allow=self.allow.get(step.id, ()))]
        before = d / "ignored_before.txt"
        if results[0].ok and self.security["ignored_files"] and before.is_file():
            results.append(security.ignored_gate(self.target, before.read_text(encoding="utf-8").splitlines(),
                                                 allow=self.security["ignored_allow"]))
        if results[-1].ok:
            results.append(gates.check(self.target, timeout=t))
        if results[-1].ok:
            results.append(gates.run_done(self.target, step.hecho_cuando,
                                          plan=_read(d / "plan.md"), timeout=t))
        if results[-1].ok and (self.security["cargo_audit"] or self.security["pip_audit"]):
            if security.deps_changed(self.target, phase_branch(step.phase)):
                results.append(security.audit_gate(self.target, self.ops.base_ref(), self.security, timeout=t,
                                                   baseline=self.audit_baseline))
                if results[-1].ok and results[-1].output:
                    self._note(step, f"dependencias: {results[-1].output}")
                self._warn_audit(step, results[-1].warnings)
            else:
                self._note(step, "dependencias: se salta (el paso no cambia ficheros de dependencias)")
        summary = "\n".join(f"{g.name}: {'ok' if g.ok else 'FALLA'}{' (omitida)' if g.skipped else ''}"
                            for g in results)
        (d / "gates.txt").write_text(summary + "\n", encoding="utf-8", newline="\n")
        bad = results[-1]
        if bad.ok:
            return "commit"
        if bad.fault == "planner":
            (d / "plan.md").unlink(missing_ok=True)
            return self._fail(step, "plan", f"la comprobación del plan falló: {bad.output}", "plan_feedback.md")
        if bad.fault == "tool":
            self._block(step, f"la puerta {bad.name} no pudo ejecutarse: {bad.output}")
        text = bad.output if bad.name in ("diff", "ignorados", "dependencias") else self._summarize(step, bad.output)
        return self._fail(step, "implement", f"Falla la puerta {bad.name}:\n{text}")

    def _warn_audit(self, step, warnings):
        """Avisa de las vulnerabilidades que ya están en main, solo cuando la lista cambia."""
        text = "; ".join(warnings)
        if not text or self.state.get_setting("audit_warned", "") == text:
            return
        self.state.set_setting("audit_warned", text)
        self._note(step, f"aviso de dependencias (ya en main): {text}")
        self.channel.notify(f"{step.id}: vulnerabilidades que ya están en main (no bloquean): {text[:1500]}")

    def _stage_commit(self, step):
        self._record_decisions(step)
        if self.security["gitleaks"]:
            gate = security.secret_gate(self.target, timeout=self.gate_timeout)
            if not gate.ok:
                if gate.fault != "tool":  # /retry vuelve al implementador para que lo quite
                    self.state.set_stage(step.id, "implement")
                    (self.runs_dir(step) / "feedback.md").write_text(
                        "gitleaks encontró secretos; quítalos del código (no los copies a ningún sitio):\n"
                        + gate.output + "\n", encoding="utf-8", newline="\n")
                self._block(step, "posible secreto en los cambios, no se ha hecho commit:\n" + gate.output
                            if gate.fault != "tool" else gate.output)
        s = self.state.get(step.id)
        if s.fixes or s.ci_fails:
            msg = f"fix: {step.id} correcciones tras revisión o CI"
        else:
            msg = f"feat: {step.id} {step.title}"
        self.ops.commit(msg[:72])
        return "review"

    def _stage_review(self, step):
        d = self.runs_dir(step)
        review = d / "review.json"
        review.unlink(missing_ok=True)
        base = phase_branch(step.phase)
        before = gates.snapshot(self.target)
        decided = decisions_section(_read(d / "plan.md"))
        extra = (f"{self._extra(step)}\n\n" if step.id in self.allow else "")
        extra += (f"Rama base: {base}. Mira el cambio con `git diff {base}`.\n\n"
                 f"Resumen del diff:\n{self.ops.diff_stat(base)}\n\n"
                 f"Puertas del orquestador:\n{_read(d / 'gates.txt').strip()}")
        if decided:
            extra += ("\n\n## Decisiones tomadas por el agente (comprueba que son razonables y que ninguna "
                      f"debió preguntarse al usuario)\n{decided}")
        _, err = self._call("reviewer", build_card(step, d, extra), step)
        if err:
            return self._fail(step, "review", err)
        integrity = gates.check_integrity(self.target, before, "reviewer")
        if not integrity.ok:
            self._block(step, integrity.output)
        try:
            approved, issues = parse_review(_read(review))
        except ValueError as e:
            return self._fail(step, "review", str(e))
        minor = [i for i in issues if i.get("severity") not in _SEVERE]
        if approved:
            self._note(step, "revisor: aprobado")
            if minor:
                self._note(step, "observaciones menores del revisor: " + "; ".join(
                    f"{i.get('file') or '(general)'}: {i.get('message', '')}" for i in minor))
            return "ci"
        lines = [f"- [{i.get('severity', '?')}] {i.get('file') or '(general)'}: {i.get('message', '')}"
                 for i in issues]
        (d / "feedback.md").write_text("El revisor pide cambios:\n" + "\n".join(lines) + "\n",
                                       encoding="utf-8", newline="\n")
        fixes = self.state.add_fix(step.id)
        self._note(step, f"revisor: cambios {fixes}: " + "; ".join(lines))
        if fixes <= self.max_fixes:
            return "implement"
        severe = [i for i in issues if i.get("severity") in _SEVERE]
        if not severe:  # solo quedan observaciones menores: se aprueba y se anotan
            (d / "feedback.md").unlink(missing_ok=True)
            what = "; ".join(f"{i.get('file') or '(general)'}: {i.get('message', '')}" for i in issues)
            self._note(step, f"aprobado automáticamente con observaciones menores sin corregir: {what}")
            self.state.add_decision(
                step.id, "loop", f"Aprobado con {len(issues)} observaciones menores sin corregir: {what}"[:300])
            return "ci"
        if fixes <= self.max_fixes + self.extra_fixes:
            self._note(step, f"ronda extra automática {fixes - self.max_fixes}/{self.extra_fixes}")
            return "implement"
        q = questions.build(
            titulo="Revisión sin acuerdo",
            problema="El revisor sigue encontrando fallos tras varias rondas de correcciones.",
            por_que_importa="Seguir cuesta dinero y tiempo, y aprobar deja fallos sin arreglar.",
            motivo="coste", recomendada="A",
            opciones=[("A", "Otra ronda de correcciones", "Cuesta unos minutos y algo de dinero más."),
                      ("B", "Aprobar tal como está", "Se queda con los fallos que señala el revisor.")],
            detalles="\n".join(lines))
        answer, reply = self._decide(step, q)
        if str(answer).upper() == "A":
            self.state.reset_counters(step.id, "otra ronda")
            return "implement"
        if str(answer).upper() == "B":
            (d / "feedback.md").unlink(missing_ok=True)
            self.state.add_decision(step.id, "loop", f"Aprobado tal cual con fallos del revisor pendientes: {reply}"[:300])
            return "ci"
        self._block(step, "el revisor sigue rechazando y no hay una respuesta válida")

    def _stage_ci(self, step):
        if not self.ci_enabled:
            return "finish"
        branch = step_branch(step.id)
        pushed = self.ops.push(branch)
        if pushed != branch:  # la rama del paso cambió de historia (rebase): no se reescribe el remoto
            self._note(step, f"copia de seguridad en {pushed} (la rama {branch} del remoto tiene otra historia)")
            self.channel.notify(f"{step.id}: {branch} ya estaba en el remoto con otra historia; "
                                f"no se fuerza: copia de seguridad en {pushed}. Sin CI por paso; se mira en el PR de fase.")
            return "finish"
        if not self.ci_per_step:  # se publica (copia de seguridad) pero no se espera: la CI se mira en el PR de fase
            return "finish"
        res = self.ops.wait_ci(branch)
        if res.ok:
            return "finish"
        if res.workflow_error:  # no son los tests: reintentar no arregla un workflow roto
            self._block(step, "la CI no llegó a arrancar: el workflow tiene un error propio (no son los tests). "
                              "Arregla el fichero de .github/workflows/ y usa /retry. No reintento. " + res.output)
        fails = self.state.add_ci_fail(step.id)
        why = res.output if res.missing else self._summarize(step, res.output)
        if fails >= self.max_ci_failures:
            self._block(step, f"la CI falló {fails} veces. {why[:300]}")
        (self.runs_dir(step) / "feedback.md").write_text(
            f"La CI falló ({fails}/{self.max_ci_failures}):\n{why}\n", encoding="utf-8", newline="\n")
        return "implement"

    def _stage_finish(self, step):
        self.ops.finish_step(step.id, step.phase)
        return DONE

    # ---------- una fase ----------

    def run(self, only_phase=None):
        """Recorre las fases en orden. Devuelve "done", "blocked" o "paused"."""
        phases = list(dict.fromkeys(s.phase for s in self.steps))
        for phase in phases:
            if only_phase and phase != only_phase:
                continue
            outcome = self._run_phase(phase)
            if outcome != DONE:
                return outcome
        return DONE

    def _runnable(self, steps):
        return [s for s in steps
                if self._status(s.id) not in (*FINISHED, "blocked", "failed")
                and all(self._status(d) in FINISHED for d in s.depende)]

    def _phase_cost(self, steps):
        return sum(self.state.get(s.id).cost for s in steps)

    def _announce_stop(self, phase, steps, why):
        stuck = [s.id for s in steps if self._status(s.id) in ("blocked", "failed")]
        waiting = [s.id for s in steps if self._status(s.id) == "pending"]
        parts = [f"Fase {phase} parada: {why}."]
        if stuck:
            parts.append(f"Bloqueados: {', '.join(stuck)}.")
        if waiting:
            parts.append(f"Esperan: {', '.join(waiting)}.")
        self.channel.notify(" ".join(parts))

    def _run_phase(self, phase):
        steps = [s for s in self.steps if s.phase == phase]
        row = self.state.phase(phase)
        if row and row[0] == "merged":
            return DONE
        if not row and all(self._status(s.id) in FINISHED for s in steps):
            return DONE  # hecha desde el timeline: no hay nada que fusionar
        while True:
            self.channel.pump()
            if self._halt():
                return PAUSED
            runnable = self._runnable(steps)
            for s in runnable:  # los manuales se avisan en cuanto se pueden hacer, sin parar el resto
                if self._cls(s) == "manual" and self.state.get(s.id).stage != "waiting":
                    self.state.set_stage(s.id, "waiting")
                    self.channel.notify(f"Paso manual {s.id}: haz esto y márcalo hecho.\n\n{timeline.card(s)}")
            auto = [s for s in runnable if self._cls(s) != "manual"]
            if auto:
                if self.phase_usd and self._phase_cost(steps) >= self.phase_usd:
                    self.channel.notify(f"Presupuesto de la fase {phase} superado: "
                                        f"${self._phase_cost(steps):.2f} de ${self.phase_usd:.2f}.")
                    self._announce_stop(phase, steps, "presupuesto de la fase")
                    return BLOCKED
                if not self.state.phase(phase):
                    self.state.set_phase(phase, "open")
                    self._renew_audit_baseline(phase)
                outcome = self.run_step(auto[0].id)
                if outcome != DONE:
                    if outcome == BLOCKED:
                        self._announce_stop(phase, steps, f"{auto[0].id} bloqueado")
                    return outcome
                continue
            manual = [s for s in runnable if self._cls(s) == "manual"]
            if manual:
                self._reopened.discard(manual[0].id)
                if self.channel.wait_manual(manual[0].id):
                    if self._status(manual[0].id) != "skipped":  # un /skip no se pisa con done
                        self.state.set_status(manual[0].id, "done")
                    self.state.set_stage(manual[0].id, "")
                    continue
                if manual[0].id in self._reopened:  # /revisar durante la espera: se cancela y se vuelve a avisar
                    self._reopened.discard(manual[0].id)
                    continue
                self._announce_stop(phase, steps, f"el paso manual {manual[0].id} no está hecho")
                return BLOCKED
            break
        if any(self._status(s.id) not in FINISHED for s in steps):
            self._announce_stop(phase, steps, "no quedan pasos que el piloto pueda ejecutar")
            return BLOCKED
        return self._finish_phase(phase, steps)

    def _renew_audit_baseline(self, phase):
        """Al abrir la fase: guarda las vulnerabilidades que el entorno del objetivo ya tiene (referencia de la
        puerta de dependencias). Si falla no bloquea: la puerta tomará la referencia cuando haga falta."""
        why = security.refresh_baseline(self.target, self.security, self.audit_baseline, timeout=self.gate_timeout)
        if why:
            self.channel.notify(f"Fase {phase}: no pude guardar la línea base de la auditoría de dependencias. {why[:600]}")

    def _pr_body(self, steps):
        def lines(group):
            return "\n".join(f"- {s.id} · {s.title} (${self.state.get(s.id).cost:.2f})" for s in group)
        done = [s for s in steps if self._status(s.id) == "done"]
        skipped = [s for s in steps if self._status(s.id) == "skipped"]
        body = f"Pasos hechos por el piloto:\n\n{lines(done)}\n"
        if skipped:
            body += f"\nPasos saltados (sin hacer, por orden tuya):\n\n{lines(skipped)}\n"
        for s in done:  # runs/<paso>/pr.md: lo que un paso quiere dejar dicho en el PR
            notes = _read(self.runs_dir(s) / "pr.md").strip()
            if notes:
                body += f"\n## {s.id}\n\n{notes}\n"
        return body

    def _write_lessons(self, phase, steps):
        """Al cerrar la fase: el resumidor condensa lo que costó intentos o rondas en plan/lecciones.md (hasta
        10 líneas). Nunca bloquea: sin respuesta del resumidor se usa el resumen mecánico recortado."""
        if lessons.has_phase(lessons.read(self.lessons_path), phase):  # ya escritas (reanudación)
            return
        done = [s for s in steps if self._status(s.id) == "done"] or steps
        digest = lessons.digest(steps, self.state, self.runs)
        lines = []
        try:
            res = self.runner.run("summarizer", lessons.prompt(phase, digest), done[-1].id,
                                  budget_usd=max(self.step_usd - self.state.get(done[-1].id).cost, 0.5))
            self.state.add_cost(done[-1].id, res.cost)
            if res.ok:
                lines = lessons.parse_lines(res.text)
        except (BudgetExceeded, RunnerError):
            pass
        if not lines:
            lines = lessons.fallback_lines(steps, self.state, self.runs)
        lessons.write(self.lessons_path, phase, lines, f"{datetime.now():%Y-%m-%d}")
        self._note(done[-1], f"lecciones de {phase} escritas en {self.lessons_path.name}")

    def _finish_phase(self, phase, steps):
        branch = phase_branch(phase)
        try:
            if not self.ops.exists(branch):  # fase sin trabajo propio (solo pasos manuales)
                return DONE
            status = (self.state.phase(phase) or ("open", ""))[0]
            if status == "open":
                self._write_lessons(phase, steps)
                self.ops.push(branch)
                url = self.ops.open_pr(phase, f"{phase}: {steps[0].phase_title}", self._pr_body(steps))
                self.state.set_phase(phase, "pr", url)
                status = "pr"
            if status == "pr":
                if self.ci_enabled:
                    res = self.ops.wait_ci(branch)
                    if not res.ok:
                        if res.workflow_error:
                            self.channel.notify(f"La CI de la fase {phase} no llegó a arrancar: el workflow tiene un "
                                                "error propio (no son los tests). Arregla el fichero de "
                                                f".github/workflows/ y reanuda. {res.output[:300]}")
                        else:
                            self.channel.notify(f"La CI de la fase {phase} no pasa. Revísala y reanuda. "
                                                f"{res.output[:300]}")
                        return BLOCKED
                self.state.set_phase(phase, "ready")
                status = "ready"
            url = self.state.phase(phase)[1]
            skipped = [s.id for s in steps if self._status(s.id) == "skipped"]
            warn = f" Ojo: hay pasos saltados sin hacer: {', '.join(skipped)}." if skipped else ""
            self.channel.notify(f"Fase {phase} terminada: el PR a main está listo para que lo fusiones. "
                                f"{url}{warn}")
            if not self.ops.wait_merged(phase, merge_poll_s=self.merge_poll_s, stop=self._halt):
                return PAUSED
            self.state.set_phase(phase, "merged")
            self.channel.notify(f"Fase {phase} fusionada en main.")
            return DONE
        except GitOpsError as e:
            self.channel.notify(f"Fase {phase}: error de git: {e}")
            return BLOCKED


def run_with_idle(loop, channel, only_phase=None):
    """`loop.run` y, al pararse (todo hecho, bloqueado o en pausa), sigue escuchando por el canal.

    `channel.idle(resultado)` devuelve True cuando llegó una orden que cambia algo (/resume, /retry,
    /skip, /revisar) y el bucle vuelve a mirar; con False (/stop, o la consola, que no espera) se
    devuelve el resultado. Con Telegram se queda escuchando (resumen diario y comandos incluidos)
    hasta /stop o Ctrl+C, también cuando ya no hay trabajo."""
    while True:
        outcome = loop.run(only_phase=only_phase)
        if outcome == DONE and getattr(channel, "listens", False):
            channel.notify("Sin trabajo pendiente: todo hecho. Sigo escuchando (resumen diario y "
                           "comandos); /stop para salir.")
        if not channel.idle(outcome):
            return outcome
