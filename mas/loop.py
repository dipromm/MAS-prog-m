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
from datetime import datetime
from pathlib import Path

from mas import gates, policy, timeline
from mas.gitops import GitOpsError, phase_branch, step_branch
from mas.runner import BudgetExceeded, RunnerError, RunnerTimeout

DONE, BLOCKED, PAUSED = "done", "blocked", "paused"
FINISHED = ("done", "skipped")  # un paso saltado cuenta como resuelto para lo que depende de él
NEEDS_OK = ("critical", "training")  # `training`: hoy solo el OK del plan; lanzar y vigilar el entreno no está
STATUS_OF = {"prepare": "planning", "plan": "planning", "approve": "planning", "implement": "running",
             "gates": "running", "commit": "running", "review": "review", "ci": "running",
             "finish": "running"}
SUMMARY_LINES = 200  # últimas líneas de un fallo que se pasan al resumidor
_OPTION_RE = re.compile(r"^([A-Za-z]):\s*(.*)$")
_SEVERE = ("high", "medium")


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


def _read(path):
    return path.read_text(encoding="utf-8") if path.is_file() else ""


class Loop:
    def __init__(self, cfg, root, steps, classes, state, runner, ops, channel):
        self.cfg, self.root, self.steps, self.classes = cfg, Path(root), steps, classes
        self.state, self.runner, self.ops, self.channel = state, runner, ops, channel
        self.by_id = {s.id: s for s in steps}
        lc = cfg.get("loop", {})
        self.max_fixes = lc.get("max_fixes", 2)
        self.max_ci_failures = lc.get("max_ci_failures", 3)
        self.merge_poll_s = lc.get("merge_poll_s", 60)
        self.max_attempts = cfg["budgets"].get("max_attempts", 3)
        self.step_usd = cfg["budgets"]["step_usd"]
        self.phase_usd = cfg["budgets"].get("phase_usd")
        self.runs = self.root / cfg["paths"].get("runs", "runs")
        self.target = Path(cfg["paths"]["target"])
        self.ci_enabled = cfg.get("ci", {}).get("enabled", True)
        self.gate_timeout = cfg.get("gates", {}).get("timeout_s", gates.TIMEOUT_S)
        self.pause_flag = self.runs / "pause.flag"

    # ---------- utilidades ----------

    def paused(self):
        return self.pause_flag.exists()

    def runs_dir(self, step):
        return (self.runs / step.id).resolve()

    def _cls(self, step):
        return policy.class_of(self.classes, step.id)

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
        try:
            res = self.runner.run(role, card, step.id, budget_usd=remaining)
        except BudgetExceeded as e:
            self.state.add_cost(step.id, e.cost)
            self._block(step, f"presupuesto superado en {role}: {e}")
        except (RunnerTimeout, RunnerError) as e:
            return None, f"{role}: {e}"
        self.state.add_cost(step.id, res.cost)
        if not res.ok:
            return None, f"{role} no terminó ({res.subtype or 'sin resultado'}): {res.text[:200]}"
        return res, None

    def _summarize(self, step, text):
        tail = "\n".join(text.strip().splitlines()[-SUMMARY_LINES:])
        res, _ = self._call("summarizer", tail, step)
        return res.text.strip() if res and res.text.strip() else gates.trim(tail)

    def _ask(self, step, stage_hint):
        """Pasa a la persona el questions.md que dejó un rol. Si no responde o elige C, bloquea."""
        d = self.runs_dir(step)
        text = _read(d / "questions.md")
        question, options = parse_questions(text)
        answer = self.channel.ask(step.id, question, options)
        (d / "questions.md").replace(d / "questions.answered.md")
        if answer is None or answer.upper() == "C":
            self._block(step, f"pausado a petición tuya ({stage_hint}): {question}")
        letters = dict(options)
        reply = (f"{answer.upper()}: {letters[answer.upper()]}" if answer.upper() in letters
                 else f"(texto libre) {answer}")
        self._note(step, f"respuesta del usuario: {reply}")
        with open(d / "answer.md", "a", encoding="utf-8", newline="\n") as f:
            f.write(f"Pregunta: {question}\nRespuesta: {reply}\n\n")

    def _ensure_branch(self, step):
        branch = step_branch(step.id)
        if self.ops.current_branch() == branch:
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
            self.state.reset_counters(i)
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
                if self.paused():
                    return PAUSED
                if self._status(step_id) in FINISHED:  # /skip lo dio por resuelto
                    return DONE
                self.state.set_stage(step_id, stage)
                self.state.set_status(step_id, STATUS_OF[stage])
                self._note(step, f"etapa {stage}")
                stage = getattr(self, f"_stage_{stage}")(step)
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
        return gates.plan_fault(_read(plan))

    def _after_plan(self, step):
        return "approve" if self._cls(step) in NEEDS_OK else "implement"

    def _stage_plan(self, step):
        d = self.runs_dir(step)
        if (d / "questions.md").is_file():
            self._ask(step, "planificador")
            return "plan"
        if self._plan_problem(step) is None:  # plan válido de una pasada anterior (corte tras planificar)
            return self._after_plan(step)
        (d / "plan.md").unlink(missing_ok=True)
        before = gates.snapshot(self.target)
        card = build_card(step, d, self._extra(
            step, ("answer.md", "Respuestas del usuario"), ("plan_feedback.md", "Por qué se rechazó el plan anterior")))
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
        if not self.channel.approve(step.id, _read(self.runs_dir(step) / "plan.md")):
            self._block(step, "el plan no recibió tu OK")
        return "implement"

    def _stage_implement(self, step):
        d = self.runs_dir(step)
        if (d / "questions.md").is_file():
            self._ask(step, "implementador")
            return "implement"
        card = build_card(step, d, self._extra(
            step, ("answer.md", "Respuestas del usuario"),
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
        results = [gates.check_diff(self.target, phase_branch(step.phase), timeout=min(t, 120))]
        if results[0].ok:
            results.append(gates.check(self.target, timeout=t))
        if results[-1].ok:
            results.append(gates.run_done(self.target, step.hecho_cuando,
                                          plan=_read(d / "plan.md"), timeout=t))
        summary = "\n".join(f"{g.name}: {'ok' if g.ok else 'FALLA'}{' (omitida)' if g.skipped else ''}"
                            for g in results)
        (d / "gates.txt").write_text(summary + "\n", encoding="utf-8", newline="\n")
        bad = results[-1]
        if bad.ok:
            return "commit"
        if bad.fault == "planner":
            (d / "plan.md").unlink(missing_ok=True)
            return self._fail(step, "plan", f"la comprobación del plan falló: {bad.output}", "plan_feedback.md")
        text = bad.output if bad.name == "diff" else self._summarize(step, bad.output)
        return self._fail(step, "implement", f"Falla la puerta {bad.name}:\n{text}")

    def _stage_commit(self, step):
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
        extra = (f"Rama base: {base}. Mira el cambio con `git diff {base}`.\n\n"
                 f"Resumen del diff:\n{self.ops.diff_stat(base)}\n\n"
                 f"Puertas del orquestador:\n{_read(d / 'gates.txt').strip()}")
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
        if approved:
            self._note(step, "revisor: aprobado")
            return "ci"
        lines = [f"- [{i.get('severity', '?')}] {i.get('file') or '(general)'}: {i.get('message', '')}"
                 for i in issues]
        (d / "feedback.md").write_text("El revisor pide cambios:\n" + "\n".join(lines) + "\n",
                                       encoding="utf-8", newline="\n")
        fixes = self.state.add_fix(step.id)
        self._note(step, f"revisor: cambios {fixes}: " + "; ".join(lines))
        if fixes <= self.max_fixes:
            return "implement"
        options = [("A", "otra ronda de correcciones"), ("B", "aprobar tal cual"),
                   ("C", "lo decido yo, pausa")]
        answer = self.channel.ask(
            step.id, f"El revisor rechaza {step.id} por {self.max_fixes + 1}ª vez:\n" + "\n".join(lines), options)
        if answer and answer.upper() == "A":
            self.state.reset_counters(step.id)
            return "implement"
        if answer and answer.upper() == "B":
            (d / "feedback.md").unlink(missing_ok=True)
            return "ci"
        self._block(step, "el revisor sigue rechazando y lo dejas en pausa")

    def _stage_ci(self, step):
        if not self.ci_enabled:
            return "finish"
        branch = step_branch(step.id)
        self.ops.push(branch)
        res = self.ops.wait_ci(branch)
        if res.ok:
            return "finish"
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
            if self.paused():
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
                outcome = self.run_step(auto[0].id)
                if outcome != DONE:
                    if outcome == BLOCKED:
                        self._announce_stop(phase, steps, f"{auto[0].id} bloqueado")
                    return outcome
                continue
            manual = [s for s in runnable if self._cls(s) == "manual"]
            if manual:
                if self.channel.wait_manual(manual[0].id):
                    if self._status(manual[0].id) != "skipped":  # un /skip no se pisa con done
                        self.state.set_status(manual[0].id, "done")
                    self.state.set_stage(manual[0].id, "")
                    continue
                self._announce_stop(phase, steps, f"el paso manual {manual[0].id} no está hecho")
                return BLOCKED
            break
        if any(self._status(s.id) not in FINISHED for s in steps):
            self._announce_stop(phase, steps, "no quedan pasos que el piloto pueda ejecutar")
            return BLOCKED
        return self._finish_phase(phase, steps)

    def _pr_body(self, steps):
        def lines(group):
            return "\n".join(f"- {s.id} · {s.title} (${self.state.get(s.id).cost:.2f})" for s in group)
        done = [s for s in steps if self._status(s.id) == "done"]
        skipped = [s for s in steps if self._status(s.id) == "skipped"]
        body = f"Pasos hechos por el piloto:\n\n{lines(done)}\n"
        if skipped:
            body += f"\nPasos saltados (sin hacer, por orden tuya):\n\n{lines(skipped)}\n"
        return body

    def _finish_phase(self, phase, steps):
        branch = phase_branch(phase)
        try:
            if not self.ops.exists(branch):  # fase sin trabajo propio (solo pasos manuales)
                return DONE
            status = (self.state.phase(phase) or ("open", ""))[0]
            if status == "open":
                self.ops.push(branch)
                url = self.ops.open_pr(phase, f"{phase}: {steps[0].phase_title}", self._pr_body(steps))
                self.state.set_phase(phase, "pr", url)
                status = "pr"
            if status == "pr":
                if self.ci_enabled:
                    res = self.ops.wait_ci(branch)
                    if not res.ok:
                        self.channel.notify(f"La CI de la fase {phase} no pasa. Revísala y reanuda. {res.output[:300]}")
                        return BLOCKED
                self.state.set_phase(phase, "ready")
                status = "ready"
            url = self.state.phase(phase)[1]
            skipped = [s.id for s in steps if self._status(s.id) == "skipped"]
            warn = f" Ojo: hay pasos saltados sin hacer: {', '.join(skipped)}." if skipped else ""
            self.channel.notify(f"Fase {phase} terminada: el PR a main está listo para que lo fusiones. "
                                f"{url}{warn}")
            if not self.ops.wait_merged(phase, merge_poll_s=self.merge_poll_s, stop=self.paused):
                return PAUSED
            self.state.set_phase(phase, "merged")
            self.channel.notify(f"Fase {phase} fusionada en main.")
            return DONE
        except GitOpsError as e:
            self.channel.notify(f"Fase {phase}: error de git: {e}")
            return BLOCKED


def run_with_idle(loop, channel, only_phase=None):
    """`loop.run` y, si se para (bloqueado o en pausa), espera órdenes del usuario por el canal.

    `channel.idle(resultado)` devuelve True cuando llegó /resume, /retry o /skip; con False
    (consola) no espera y se devuelve el resultado."""
    while True:
        outcome = loop.run(only_phase=only_phase)
        if outcome == DONE or not channel.idle(outcome):
            return outcome
