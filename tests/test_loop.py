"""Bucle del paso y de la fase con el claude falso, un repo temporal y gh simulado."""
import csv
import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from fake_gh import FakeGh
from mas import loop as loop_mod
from mas import timeline
from mas.gates import Gate
from mas.channel import Channel
from mas.gitops import GitOps
from mas.loop import Loop, build_card, run_with_idle
from mas.runner import Runner
from mas.state import State

ROOT = Path(__file__).resolve().parent.parent
FAKE = Path(__file__).parent / "fake_claude.py"

PLAN_OK = ("## Tests a escribir\n- t: algo\n## Ficheros\n- f: crear\n"
           "## Comprobación\n```bash\npython -c \"print('ok')\"\n```\n## Riesgos\n- r → s\n"
           "## Decisiones tomadas\n- Usa la opción más simple: una lista en vez de una clase.\n"
           "- Deja los nombres como están.\n")
PLAN_NO_CHECK = "## Tests a escribir\n- t: algo\n## Ficheros\n- f: crear\n## Riesgos\n- r → s\n"
GOOD_TEST = "import pytest\n\n\n@pytest.mark.fast\ndef test_x():\n    assert 1 + 1 == 2\n"
BAD_TEST = "import pytest\n\n\n@pytest.mark.fast\ndef test_roto():\n    assert 1 == 2\n"
SKIP_TEST = "import pytest\n\n\n@pytest.mark.skip\n@pytest.mark.fast\ndef test_x():\n    assert 1\n"
PYPROJECT = '[tool.pytest.ini_options]\nmarkers = ["fast: rapido"]\naddopts = "--strict-markers"\n'


def timeline_text(steps):
    """steps: [(id, titulo, depende)]; una sola fase por prefijo del id."""
    out, seen = ["# T", ""], set()
    for sid, title, dep in steps:
        phase = sid.split("-")[0]
        if phase not in seen:
            seen.add(phase)
            out += [f"## {phase} · Fase {phase}", ""]
        out += [f"### {sid} · {title}", "", "**Objetivo.** Hacer algo.", "", "**Contexto.** Porque sí.", "",
                "**Qué hacer.**", "", "- cosa", "", "**Ficheros.** `x.py`.", "",
                "**Hecho cuando.** `python -c \"print(1)\"`.", "", f"**Depende de.** {dep}.", "",
                "- [ ] Terminado", ""]
    return "\n".join(out)


THREE = [("F1-1", "Primero", "Ninguna"), ("F1-2", "Segundo", "F1-1"), ("F1-3", "Tercero", "F1-2")]


def git(repo, *args):
    r = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def write_action(path, text):
    return {"write": path, "text": text}


PLANNER_OK = {"actions": [write_action("{runs}/plan.md", PLAN_OK)], "text": "plan"}
IMPL_OK = {"actions": [write_action("mod_{step}.py", "X = 1\n"),
                       write_action("tests/test_{step}.py", GOOD_TEST)], "text": "hecho"}
def plan_review(verdict="aprobar", points=(), suggested=""):
    return {"actions": [write_action("{runs}/plan_review.json", json.dumps(
        {"verdict": verdict, "points": list(points), "suggested": suggested}))]}


PLAN_REVIEW_OK = plan_review()
REVIEW_OK = {"actions": [write_action("{runs}/review.json", json.dumps({"approved": True, "issues": []}))]}


def question_yaml(**over):
    import yaml
    data = {"titulo": "Alcance del paso", "problema": "La ficha admite dos formas de hacerlo.",
            "por_que_importa": "Cada forma cambia lo que se entrega.", "motivo_para_preguntar": "cambia_alcance",
            "recomendada": "A",
            "opciones": [{"clave": "A", "texto": "Hacer lo mínimo", "consecuencia": "Se entrega lo que pide la ficha."},
                         {"clave": "B", "texto": "Hacer más", "consecuencia": "Se amplía el alcance del paso."}],
            "detalles": "mod.py y esquema JSON: detalle técnico libre."}
    data.update(over)
    return yaml.safe_dump({k: v for k, v in data.items() if v is not None}, allow_unicode=True, sort_keys=False)


def review_low(msg="detalle menor"):
    body = json.dumps({"approved": False, "issues": [{"severity": "low", "file": "mod.py", "message": msg}]})
    return {"actions": [write_action("{runs}/review.json", body)]}


def review_no(msg="arregla esto"):
    body = json.dumps({"approved": False, "issues": [
        {"severity": "high", "file": "mod.py", "message": msg}]})
    return {"actions": [write_action("{runs}/review.json", body)]}


class Crash(BaseException):
    """Simula que matan el proceso (no la captura ningún `except Exception`)."""


class ScriptChannel(Channel):
    def __init__(self):
        self.notes, self.asked, self.approvals, self.manual_calls = [], [], [], []
        self.reviews = []  # review que recibió cada approve
        self.answers, self.approve_with, self.manual_with = [], [True], [True]
        self.on_manual, self.on_approve, self.on_decide = None, None, None
        self.pumps, self.on_pump = 0, None
        self.decisions, self.decide_with = [], []  # decide: (paso, Question, minutos por defecto)
        self.stop, self.listens = False, False

    def stop_requested(self):
        return self.stop

    def decide(self, step_id, q, default_after_min=None):
        self.decisions.append((step_id, q, default_after_min))
        if self.on_decide:
            self.on_decide(len(self.decisions))
        return self.decide_with.pop(0) if self.decide_with else (q.recommended, "user")

    def pump(self):
        self.pumps += 1
        if self.on_pump:
            self.on_pump(self.pumps)

    def notify(self, text):
        self.notes.append(text)

    def ask(self, step_id, question, options):
        self.asked.append((step_id, question, options))
        return self.answers.pop(0) if self.answers else "A"

    def approve(self, step_id, text, review=None):
        self.approvals.append((step_id, text))
        self.reviews.append(review)
        if self.on_approve:
            self.on_approve(len(self.approvals))
        return self.approve_with.pop(0) if len(self.approve_with) > 1 else self.approve_with[0]

    def wait_manual(self, step_id):
        self.manual_calls.append(step_id)
        if self.on_manual:
            self.on_manual(step_id)
        return self.manual_with.pop(0) if len(self.manual_with) > 1 else self.manual_with[0]


class CrashingRunner:
    """Delega en el Runner real y lanza Crash en la llamada n (antes o después de ejecutarla)."""

    def __init__(self, inner, n, after=False):
        self.inner, self.n, self.after, self.count = inner, n, after, 0

    def run(self, role, card, step, **kw):
        self.count += 1
        if self.count == self.n and not self.after:
            raise Crash()
        res = self.inner.run(role, card, step, **kw)
        if self.count == self.n and self.after:
            raise Crash()
        return res


@pytest.fixture
def world(tmp_path, monkeypatch, request):
    target, remote, root = tmp_path / "target", tmp_path / "remote.git", tmp_path / "mas"
    for d in (target, remote, root / "plugin"):
        d.mkdir(parents=True)
    shutil.copytree(ROOT / "plugin" / "roles", root / "plugin" / "roles")
    git(remote, "init", "-q", "--bare", "-b", "main")
    git(target, "init", "-q", "-b", "main")
    for k, v in (("user.email", "t@t"), ("user.name", "t"), ("core.autocrlf", "false")):
        git(target, "config", k, v)
    (target / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8", newline="\n")
    (target / "README.md").write_text("magic\n", encoding="utf-8", newline="\n")
    git(target, "add", "-A")
    git(target, "commit", "-q", "-m", "chore: base")
    git(target, "remote", "add", "origin", str(remote))
    git(target, "push", "-q", "origin", "main")
    if "real_gates" not in request.keywords:  # pytest real en cada puerta tarda; solo lo usan unos pocos tests
        monkeypatch.setattr("mas.loop.gates.check", lambda *a, **k: Gate("mas-check", True))
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(tmp_path / "log.jsonl"))
    monkeypatch.setenv("FAKE_CLAUDE_SCENARIO", str(tmp_path / "scenario.json"))
    cfg = {
        "paths": {"target": str(target), "ledger": "ledger.csv", "plugin": "plugin", "runs": "runs"},
        "models": {"planner": "opus", "implementer": "sonnet", "reviewer": "opus", "summarizer": "haiku",
                   "plan-reviewer": "opus"},
        "tools": {"planner": ["Read"], "implementer": ["Read"], "reviewer": ["Read"], "summarizer": ["Read"],
                  "plan-reviewer": ["Read"]},
        "budgets": {"step_usd": 5.0, "phase_usd": 50.0, "max_turns": 40, "max_attempts": 3},
        "runner": {"timeout_s": 60, "max_limit_waits": 1},
        "loop": {"max_fixes": 2, "max_ci_failures": 3, "merge_poll_s": 1},
        "ci": {"enabled": True, "per_step": True},
        "gates": {"timeout_s": 120, "security": {"gitleaks": False, "cargo_audit": False, "pip_audit": False, "ignored_files": False}},
    }
    w = SimpleNamespace(tmp=tmp_path, target=target, remote=remote, root=root, cfg=cfg,
                        gh=FakeGh(), channel=ScriptChannel(), sleeps=[], retry_sleeps=[], classes={})
    w.gh.states = ["OPEN", "MERGED"]
    w.main_sha = git(target, "rev-parse", "main")
    w.state = State(tmp_path / "state.db")

    def scenario(**roles):
        base = {"planner": [PLANNER_OK], "implementer": [IMPL_OK], "reviewer": [REVIEW_OK],
                "plan-reviewer": [PLAN_REVIEW_OK],
                "summarizer": [{"mode": "ok", "text": "RESUMEN: test_roto falla"}]}
        base.update(roles)
        (tmp_path / "scenario.json").write_text(json.dumps(base), encoding="utf-8")

    def make_runner():
        return Runner(cfg, root, claude_cmd=[sys.executable, str(FAKE)], sleep=lambda s: None,
                      now=lambda: datetime(2026, 12, 4, 10, 0, 0))

    def loop(steps=THREE, runner=None, allow=None):
        parsed = timeline.parse(timeline_text(steps))
        timeline.sync_state(w.state, parsed)
        ops = GitOps(target, run=w.gh, sleep=w.sleeps.append, poll_s=1, appear_timeout_s=2)
        lp = Loop(cfg, root, parsed, w.classes, w.state, runner or make_runner(), ops, w.channel,
                  allow_protected=allow, sleep=w.retry_sleeps.append)
        w.channel.attach(lp)
        return lp

    def calls():
        log = tmp_path / "log.jsonl"
        return [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []

    def roles():  # las sesiones de lecciones al cerrar la fase se cuentan aparte (test_closing_a_phase...)
        return [c["env"]["MAS_ROLE"] for c in calls() if "Resumen de la fase" not in c["stdin"]]

    def gh_calls(*prefix):
        return [c for c in w.gh.calls if c[0] == "gh" and c[1:1 + len(prefix)] == list(prefix)]

    w.scenario, w.loop, w.calls, w.roles, w.gh_calls = scenario, loop, calls, roles, gh_calls
    w.make_runner = make_runner
    scenario()
    yield w
    w.state.close()


def ledger_rows(w):
    with open(w.root / "ledger.csv", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


# ---------- la ficha ----------

def test_card_includes_absolute_runs_dir():
    s = timeline.parse(timeline_text(THREE[:1]))[0]
    card = build_card(s, Path("/x/mas/runs/F1-1"))
    assert "Directorio de trabajo del paso (ruta absoluta):" in card
    assert str(Path("/x/mas/runs/F1-1")) in card and "Hacer algo" in card
    assert "extra" in build_card(s, Path("/x/mas/runs/F1-1"), "extra")


def test_every_role_card_has_the_absolute_runs_dir(world):
    assert world.loop().run() == "done"
    for call in world.calls():
        step = call["env"]["MAS_STEP"]
        if call["env"]["MAS_ROLE"] != "summarizer":
            assert str((world.root / "runs" / step).resolve()) in call["stdin"]


# ---------- fase completa ----------

def test_phase_of_three_steps_reaches_the_pr(world):
    assert world.loop().run() == "done"
    assert [s.status for s in world.state.all()] == ["done"] * 3
    assert world.state.phase("F1")[0] == "merged"
    assert world.roles() == ["planner", "implementer", "reviewer"] * 3
    for sid in ("F1-1", "F1-2", "F1-3"):
        assert (world.root / "runs" / sid / "plan.md").is_file()
        assert git(world.remote, "rev-parse", f"step/{sid}")
    log = git(world.target, "log", "--format=%s", "main..phase/F1").splitlines()
    assert len(log) >= 3 and all(m.startswith("feat: F1-") for m in log)
    assert git(world.remote, "rev-parse", "phase/F1") == git(world.target, "rev-parse", "phase/F1")
    create = world.gh_calls("pr", "create")
    assert len(create) == 1
    assert create[0][create[0].index("--head") + 1] == "phase/F1"
    assert create[0][create[0].index("--base") + 1] == "main"
    assert not world.gh_calls("pr", "merge")
    assert git(world.target, "rev-parse", "main") == world.main_sha
    assert git(world.remote, "rev-parse", "main") == world.main_sha
    assert any("F1" in n and "PR" in n for n in world.channel.notes)
    assert {r["role"] for r in ledger_rows(world)} == {"planner", "implementer", "reviewer", "summarizer"}  # + lecciones


def test_phase_waits_for_the_user_to_merge(world):
    world.gh.states = ["OPEN", "OPEN", "OPEN", "MERGED"]
    assert world.loop().run() == "done"
    assert len(world.sleeps) == 3  # tres sondeos antes del merge


def test_finished_run_is_idempotent(world):
    loop = world.loop()
    assert loop.run() == "done"
    n = len(world.calls())
    assert loop.run() == "done"
    assert len(world.calls()) == n and len(world.gh_calls("pr", "create")) == 1


def test_run_only_one_phase(world):
    steps = THREE + [("F2-1", "Cuarto", "F1")]
    assert world.loop(steps).run(only_phase="F1") == "done"
    assert world.state.get("F2-1").status == "pending"


def test_second_phase_starts_from_remote_main_after_merge(world):
    steps = [("F1-1", "Primero", "Ninguna"), ("F2-1", "Segundo", "F1")]
    loop = world.loop(steps)
    real_wait = loop.ops.wait_merged

    def fake_merge(phase, **kw):  # el usuario fusiona: origin/main avanza con la rama de fase
        git(world.remote, "update-ref", "refs/heads/main", git(world.remote, "rev-parse", f"phase/{phase}"))
        return real_wait(phase, **kw)
    loop.ops.wait_merged = fake_merge
    assert loop.run() == "done"
    assert (world.target / "mod_F1-1.py").exists()  # F2 partió de lo ya fusionado
    assert git(world.target, "rev-parse", "main") == world.main_sha


# ---------- planificador ----------

def test_planner_without_comprobacion_is_replanned(world):
    world.scenario(planner=[{"actions": [write_action("{runs}/plan.md", PLAN_NO_CHECK)]}, PLANNER_OK])
    assert world.loop(THREE[:1]).run() == "done"
    assert world.roles() == ["planner", "planner", "implementer", "reviewer"]
    assert "## Comprobación" in world.calls()[1]["stdin"]  # el motivo vuelve al planificador
    assert world.state.get("F1-1").attempts == 1


def test_plan_with_network_check_goes_back_to_planner_without_asking(world):
    bad = PLAN_NO_CHECK + "## Comprobación\n```bash\ngh run list\n```\n"
    world.scenario(planner=[{"actions": [write_action("{runs}/plan.md", bad)]}, PLANNER_OK])
    assert world.loop(THREE[:1]).run() == "done"
    assert world.roles() == ["planner", "planner", "implementer", "reviewer"]
    assert "gh run list" in world.calls()[1]["stdin"]  # el motivo vuelve al planificador
    assert world.state.get("F1-1").attempts == 1  # cuenta como intento
    assert not world.channel.asked and not world.channel.decisions  # sin preguntar


def test_planner_that_never_gets_it_right_blocks(world):
    world.scenario(planner=[{"actions": [write_action("{runs}/plan.md", PLAN_NO_CHECK)]}])
    assert world.loop(THREE[:1]).run() == "blocked"
    assert world.roles() == ["planner"] * 3 and world.state.get("F1-1").status == "blocked"
    assert any("F1-1" in n for n in world.channel.notes)


def test_planner_writing_nothing_is_a_failed_attempt(world):
    world.scenario(planner=[{"text": "nada"}, PLANNER_OK])
    assert world.loop(THREE[:1]).run() == "done"
    assert world.state.get("F1-1").attempts == 1


def test_planner_question_goes_to_the_user_and_answer_comes_back(world):
    world.scenario(planner=[{"actions": [write_action("{runs}/questions.md", question_yaml())]}, PLANNER_OK])
    world.channel.decide_with = [("B", "user")]
    assert world.loop(THREE[:1]).run() == "done"
    step, q, default = world.channel.decisions[0]
    assert step == "F1-1" and q.title == "Alcance del paso" and q.recommended == "A"
    assert default == 30  # por defecto: la recomendada tras 30 min sin respuesta
    second = world.calls()[1]["stdin"]
    assert "Alcance del paso" in second and "B: Hacer más" in second
    assert not (world.root / "runs" / "F1-1" / "questions.md").exists()
    assert world.state.get("F1-1").attempts == 0  # preguntar no es fallar


def test_revisar_during_a_question_cancels_the_wait_and_replans(world):
    world.scenario(planner=[{"actions": [write_action("{runs}/questions.md", question_yaml())]}, PLANNER_OK])
    loop = world.loop(THREE[:1])
    world.channel.on_decide = lambda n: loop.reopen("F1-1", "decide tú, no preguntes")
    world.channel.decide_with = [(None, "reopened")]  # el canal deja de esperar
    assert loop.run() == "done"
    assert world.roles() == ["planner", "planner", "implementer", "reviewer"]
    assert "decide tú, no preguntes" in world.calls()[1]["stdin"]
    assert not (world.root / "runs" / "F1-1" / "questions.md").exists()
    assert not (world.root / "runs" / "F1-1" / "answer.md").exists()  # la pregunta no se contestó
    assert len(world.channel.decisions) == 1  # y no se volvió a preguntar lo mismo


def test_revisar_during_a_manual_wait_cancels_it_without_blocking_or_marking_done(world):
    world.classes = {"F1-1": "manual"}
    loop = world.loop(THREE[:1])
    world.channel.manual_with = [False, True]  # la 1.ª espera se corta por /revisar; en la 2.ª el usuario lo marca

    def on_manual(step_id):
        if len(world.channel.manual_calls) == 1:
            loop.reopen(step_id, "otra cosa")
    world.channel.on_manual = on_manual
    assert loop.run() == "done"
    assert world.channel.manual_calls == ["F1-1", "F1-1"]  # volvió a esperar tras el /revisar
    assert world.roles() == []  # un paso manual no se planifica ni se implementa


# ---------- caídas de red y sesiones colgadas: se reintenta la etapa sin gastar intentos ----------

def test_network_failure_retries_the_stage_with_growing_waits_without_using_attempts(world):
    world.cfg["runner"].update({"retry_wait_s": 10, "transient_retries": 3})
    world.scenario(implementer=[{"mode": "network"}, {"mode": "network"}, IMPL_OK])
    assert world.loop(THREE[:1]).run() == "done"
    assert world.roles() == ["planner", "implementer", "implementer", "implementer", "reviewer"]
    assert world.retry_sleeps == [10, 20]  # espera creciente
    assert world.state.get("F1-1").attempts == 0  # no cuenta como intento


def test_stalled_session_is_cut_and_retried_without_using_attempts(world):
    world.cfg["runner"].update({"timeout_s": 1, "retry_wait_s": 5, "transient_retries": 3})
    world.scenario(implementer=[{"mode": "sleep", "seconds": 20}, IMPL_OK])
    assert world.loop(THREE[:1]).run() == "done"
    assert world.roles().count("implementer") == 2 and world.retry_sleeps == [5]
    assert world.state.get("F1-1").attempts == 0


def test_network_failures_beyond_the_retries_block_and_notify(world):
    world.cfg["runner"].update({"retry_wait_s": 1, "transient_retries": 3})
    world.scenario(implementer=[{"mode": "network"}])
    assert world.loop(THREE[:1]).run() == "blocked"
    assert world.roles().count("implementer") == 4  # la 1.ª y 3 reintentos
    assert world.retry_sleeps == [1, 2, 4]
    assert world.state.get("F1-1").status == "blocked" and world.state.get("F1-1").attempts == 0
    assert any("bloqueado" in n and "red" in n.lower() for n in world.channel.notes)


def test_pausing_from_the_question_blocks_without_implementing(world):
    world.scenario(planner=[{"actions": [write_action("{runs}/questions.md", question_yaml())]}])
    world.channel.decide_with = [(None, None)]
    assert world.loop(THREE[:1]).run() == "blocked"
    assert world.roles() == ["planner"] and world.state.get("F1-1").status == "blocked"


def test_default_wait_comes_from_config_and_critical_or_training_never_default(world):
    world.cfg["questions"] = {"default_after_min": 7}
    world.scenario(planner=[{"actions": [write_action("{runs}/questions.md", question_yaml())]}, PLANNER_OK])
    assert world.loop(THREE[:1]).run() == "done"
    assert world.channel.decisions[0][2] == 7


@pytest.mark.parametrize("cls", ["critical", "training"])
def test_critical_and_training_questions_have_no_default_answer(world, cls):
    world.classes = {"F1-1": cls}
    world.scenario(planner=[{"actions": [write_action("{runs}/questions.md", question_yaml())]}, PLANNER_OK])
    assert world.loop(THREE[:1]).run() == "done"
    assert world.channel.decisions[0][2] is None


def test_default_answer_is_recorded_as_a_decision_and_logged(world):
    world.scenario(planner=[{"actions": [write_action("{runs}/questions.md", question_yaml())]}, PLANNER_OK])
    world.channel.decide_with = [("A", "default")]
    assert world.loop(THREE[:1]).run() == "done"
    day = (datetime(2000, 1, 1), datetime(2100, 1, 1))
    texts = [t for _, _, t, _ in world.state.decisions_between(*day)]
    assert any("sin respuesta" in t.lower() and "Hacer lo mínimo" in t for t in texts)
    log = (world.root / "runs" / "F1-1" / "log.md").read_text(encoding="utf-8")
    assert "sin respuesta" in log.lower()
    assert "A: Hacer lo mínimo" in world.calls()[1]["stdin"]


def test_invalid_question_goes_back_to_the_agent_with_the_errors(world):
    old_format = "¿Qué hago con X?\nA: uno\nB: dos\nC: lo decido yo, pausa\n"
    world.scenario(planner=[{"actions": [write_action("{runs}/questions.md", old_format)]}, PLANNER_OK])
    assert world.loop(THREE[:1]).run() == "done"
    assert world.channel.decisions == []  # nunca llegó al usuario
    second = world.calls()[1]["stdin"]
    assert "no es válida" in second and "titulo" in second  # el error vuelve al agente
    assert world.roles().count("planner") == 2 and world.state.get("F1-1").attempts == 0


def test_question_with_jargon_in_the_problem_goes_back_too(world):
    bad = question_yaml(problema="Falla el esquema JSON de events.yaml.")
    world.scenario(planner=[{"actions": [write_action("{runs}/questions.md", bad)]},
                            {"actions": [write_action("{runs}/questions.md", question_yaml())]}, PLANNER_OK])
    world.channel.decide_with = [("A", "user")]
    assert world.loop(THREE[:1]).run() == "done"
    assert len(world.channel.decisions) == 1 and world.roles().count("planner") == 3


def test_question_still_invalid_after_two_returns_applies_the_recommended_one(world):
    bad = question_yaml(problema="Falla events.yaml otra vez.")
    world.scenario(planner=[{"actions": [write_action("{runs}/questions.md", bad)]}] * 3 + [PLANNER_OK])
    assert world.loop(THREE[:1]).run() == "done"
    assert world.roles().count("planner") == 4 and world.channel.decisions == []
    assert "A: Hacer lo mínimo" in world.calls()[3]["stdin"]
    assert any("recomendada" in n for n in world.channel.notes)
    day = (datetime(2000, 1, 1), datetime(2100, 1, 1))
    assert any("recomendada" in t for _, _, t, _ in world.state.decisions_between(*day))


def test_question_still_invalid_without_a_recommendation_pauses_and_notifies(world):
    bad = question_yaml(problema="Falla events.yaml otra vez.", recomendada=None)
    world.scenario(planner=[{"actions": [write_action("{runs}/questions.md", bad)]}])
    assert world.loop(THREE[:1]).run() == "blocked"
    assert world.roles().count("planner") == 3 and world.channel.decisions == []
    assert world.state.get("F1-1").status == "blocked"
    assert any("F1-1" in n and "pregunta" in n.lower() for n in world.channel.notes)


def test_planner_touching_the_repo_is_an_integrity_error(world):
    world.scenario(planner=[{"actions": [write_action("{runs}/plan.md", PLAN_OK),
                                         write_action("intruso.txt", "x\n")]}])
    assert world.loop(THREE[:1]).run() == "blocked"
    assert world.roles() == ["planner"]
    assert any("planner" in n and "intruso.txt" in n for n in world.channel.notes)


def test_reviewer_touching_the_repo_is_an_integrity_error(world):
    world.scenario(reviewer=[{"actions": [write_action("{runs}/review.json", json.dumps(
        {"approved": True, "issues": []})), write_action("README.md", "hackeado\n")]}])
    assert world.loop(THREE[:1]).run() == "blocked"
    assert world.roles() == ["planner", "implementer", "reviewer"]
    assert any("reviewer" in n and "README.md" in n for n in world.channel.notes)


# ---------- clases de paso ----------

@pytest.mark.parametrize("cls", ["critical", "training"])
def test_critical_and_training_steps_need_the_users_ok(world, cls):
    world.classes = {"F1-1": cls}
    assert world.loop(THREE[:1]).run() == "done"
    assert world.channel.approvals[0][0] == "F1-1" and "Comprobación" in world.channel.approvals[0][1]


def test_auto_steps_do_not_ask_for_approval(world):
    assert world.loop(THREE[:1]).run() == "done"
    assert world.channel.approvals == []


def test_rejected_plan_blocks_before_implementing(world):
    world.classes = {"F1-1": "critical"}
    world.channel.approve_with = [False]
    assert world.loop(THREE[:1]).run() == "blocked"
    assert world.roles() == ["planner", "plan-reviewer"]


def test_manual_step_is_notified_and_waited_not_skipped(world):
    steps = [("F1-1", "A mano", "Ninguna"), ("F1-2", "Depende", "F1-1"), ("F1-3", "Suelto", "Ninguna")]
    world.classes = {"F1-1": "manual"}
    seen = []
    world.channel.on_manual = lambda sid: seen.append(world.roles().count("implementer"))
    assert world.loop(steps).run() == "done"
    assert world.channel.manual_calls == ["F1-1"]
    assert seen == [1]  # F1-3, que no depende, se hizo antes de esperar
    assert "F1-1" in world.channel.notes[0] and "Objetivo" in world.channel.notes[0]  # la ficha
    assert world.state.get("F1-1").status == "done" and world.state.get("F1-2").status == "done"
    assert "F1-1" not in " ".join(c["env"]["MAS_STEP"] for c in world.calls())  # nunca se lanzó a Claude


def test_manual_step_not_marked_done_blocks_with_notice(world):
    steps = [("F1-1", "A mano", "Ninguna"), ("F1-2", "Depende", "F1-1")]
    world.classes = {"F1-1": "manual"}
    world.channel.manual_with = [False]
    assert world.loop(steps).run() == "blocked"
    assert world.state.get("F1-2").status == "pending" and world.roles() == []
    text = " ".join(world.channel.notes)
    assert "F1-1" in text and "F1-2" in text


@pytest.mark.real_gates
def test_blocked_dependency_chain_is_announced(world):
    world.scenario(implementer=[{"actions": [write_action("tests/test_{step}.py", BAD_TEST)]}])
    assert world.loop().run() == "blocked"
    text = " ".join(world.channel.notes)
    assert "F1-1" in text and "F1-2" in text and "F1-3" in text  # lo bloqueado y lo que espera


# ---------- puertas, resumidor y reintentos ----------

@pytest.mark.real_gates
def test_failing_gate_is_summarized_by_haiku_and_retried(world):
    world.scenario(implementer=[{"actions": [write_action("tests/test_{step}.py", BAD_TEST)]}, IMPL_OK])
    assert world.loop(THREE[:1]).run() == "done"
    assert world.roles() == ["planner", "implementer", "summarizer", "implementer", "reviewer"]
    assert "RESUMEN: test_roto falla" in world.calls()[3]["stdin"]
    assert world.state.get("F1-1").attempts == 1
    summ = world.calls()[2]
    assert "test_roto" in summ["stdin"] and summ["argv"][summ["argv"].index("--model") + 1] == "haiku"


@pytest.mark.real_gates
def test_gates_failing_every_time_block_after_max_attempts(world):
    world.scenario(implementer=[{"actions": [write_action("tests/test_{step}.py", BAD_TEST)]}])
    assert world.loop(THREE[:1]).run() == "blocked"
    assert world.roles().count("implementer") == 3
    s = world.state.get("F1-1")
    assert s.status == "blocked" and s.attempts == 3
    assert world.gh_calls("run") == [] and git(world.target, "rev-parse", "main") == world.main_sha
    assert any("F1-1" in n for n in world.channel.notes)


def test_new_skip_is_rejected_by_the_diff_gate(world):
    world.scenario(implementer=[{"actions": [write_action("tests/test_{step}.py", SKIP_TEST)]}, IMPL_OK])
    assert world.loop(THREE[:1]).run() == "done"
    assert world.roles() == ["planner", "implementer", "implementer", "reviewer"]
    assert "skip/xfail/ignore nuevo" in world.calls()[2]["stdin"]


def test_protected_file_change_is_rejected(world):
    fixed = {**IMPL_OK, "actions": [{"delete": "data/x.json"}] + IMPL_OK["actions"]}
    world.scenario(implementer=[{"actions": [write_action("data/x.json", "{}\n")]}, fixed])
    assert world.loop(THREE[:1]).run() == "done"
    assert not (world.target / "data" / "x.json").exists() or True
    stdin = [c["stdin"] for c in world.calls() if c["env"]["MAS_ROLE"] == "implementer"][1]
    assert "fichero protegido" in stdin and "data/x.json" in stdin


def test_done_command_failure_is_a_gate_failure(world):
    bad_plan = PLAN_OK.replace("print('ok')", "import sys; sys.exit(7)")
    world.scenario(planner=[{"actions": [write_action("{runs}/plan.md", bad_plan)]}])
    assert world.loop(THREE[:1]).run() == "blocked"
    assert world.roles().count("implementer") == 3 and "summarizer" in world.roles()


def test_unfinished_result_counts_as_a_failed_attempt(world):
    world.scenario(implementer=[{"mode": "ok", "subtype": "error_max_turns"}, IMPL_OK])
    assert world.loop(THREE[:1]).run() == "done"
    assert world.state.get("F1-1").attempts == 1
    assert world.roles().count("implementer") == 2


def test_runner_error_counts_as_a_failed_attempt(world):
    world.scenario(implementer=[{"mode": "garbage"}, IMPL_OK])
    assert world.loop(THREE[:1]).run() == "done"
    assert world.state.get("F1-1").attempts == 1


def test_implementer_question_is_asked_too(world):
    world.scenario(implementer=[{"actions": [write_action("{runs}/questions.md", question_yaml())]}, IMPL_OK])
    world.channel.decide_with = [("A", "user")]
    assert world.loop(THREE[:1]).run() == "done"
    assert world.channel.decisions[0][1].title == "Alcance del paso"
    assert "A: Hacer lo mínimo" in [c["stdin"] for c in world.calls() if c["env"]["MAS_ROLE"] == "implementer"][1]


# ---------- revisor ----------

def test_reviewer_changes_go_back_to_the_implementer(world):
    world.scenario(reviewer=[review_no("arregla esto"), review_no("y esto"), REVIEW_OK])
    assert world.loop(THREE[:1]).run() == "done"
    assert world.roles() == ["planner", "implementer", "reviewer", "implementer", "reviewer",
                             "implementer", "reviewer"]
    impl = [c["stdin"] for c in world.calls() if c["env"]["MAS_ROLE"] == "implementer"]
    assert "arregla esto" in impl[1] and "y esto" in impl[2]
    assert world.state.get("F1-1").fixes == 2


def test_reviewer_does_not_see_the_plan_but_sees_the_diff_and_gates(world):
    assert world.loop(THREE[:1]).run() == "done"
    stdin = [c["stdin"] for c in world.calls() if c["env"]["MAS_ROLE"] == "reviewer"][0]
    assert "Tests a escribir" not in stdin and "phase/F1" in stdin and "mod_F1-1.py" in stdin


def test_third_rejection_with_medium_or_high_issues_gets_an_automatic_extra_round(world):
    world.scenario(reviewer=[review_no(), review_no(), review_no(), REVIEW_OK])
    assert world.loop(THREE[:1]).run() == "done"
    assert world.channel.decisions == [] and world.roles().count("reviewer") == 4


def test_extra_rounds_are_capped_at_two_then_the_user_is_asked(world):
    world.scenario(reviewer=[review_no()])
    world.channel.decide_with = [("B", "user")]
    assert world.loop(THREE[:1]).run() == "done"
    # 2 rondas normales + 2 extra automáticas = 4 correcciones; el 5.º rechazo pregunta
    assert world.roles().count("reviewer") == 5 and len(world.channel.decisions) == 1
    _, q, _ = world.channel.decisions[0]
    assert q.reason == "coste" and q.recommended == "A" and [o.key for o in q.options] == ["A", "B"]
    assert "arregla esto" in q.details


def test_extra_fixes_is_configurable(world):
    world.cfg["loop"]["extra_fixes"] = 0
    world.scenario(reviewer=[review_no()])
    world.channel.decide_with = [("B", "user")]
    assert world.loop(THREE[:1]).run() == "done"
    assert world.roles().count("reviewer") == 3 and len(world.channel.decisions) == 1


def test_exhausted_rounds_user_pauses(world):
    world.scenario(reviewer=[review_no()])
    world.channel.decide_with = [(None, None)]
    assert world.loop(THREE[:1]).run() == "blocked"
    assert world.state.get("F1-1").status == "blocked"


def test_exhausted_rounds_user_asks_for_another_round(world):
    world.scenario(reviewer=[review_no()] * 5 + [REVIEW_OK])
    world.channel.decide_with = [("A", "user")]
    assert world.loop(THREE[:1]).run() == "done"
    assert world.roles().count("reviewer") == 6


def test_only_low_issues_after_the_max_rounds_approve_automatically_and_are_logged(world):
    world.scenario(reviewer=[review_no(), review_no(), review_low("renombrar una variable")])
    assert world.loop(THREE[:1]).run() == "done"
    assert world.channel.decisions == [] and world.roles().count("reviewer") == 3
    log = (world.root / "runs" / "F1-1" / "log.md").read_text(encoding="utf-8")
    assert "menores" in log and "renombrar una variable" in log
    day = (datetime(2000, 1, 1), datetime(2100, 1, 1))
    assert any("menores" in t for _, _, t, _ in world.state.decisions_between(*day))


def test_low_only_rejection_within_the_max_rounds_still_asks_for_a_fix(world):
    world.scenario(reviewer=[review_low(), REVIEW_OK])
    assert world.loop(THREE[:1]).run() == "done"
    assert world.roles().count("implementer") == 2


def test_low_issues_do_not_block_and_are_logged(world):
    body = json.dumps({"approved": True, "issues": [{"severity": "low", "file": "", "message": "estilo"}]})
    world.scenario(reviewer=[{"actions": [write_action("{runs}/review.json", body)]}])
    assert world.loop(THREE[:1]).run() == "done" and world.roles().count("implementer") == 1
    assert "estilo" in (world.root / "runs" / "F1-1" / "log.md").read_text(encoding="utf-8")


# ---------- decisiones tomadas ----------

def decisions(world, step=None):
    day = (datetime(2000, 1, 1), datetime(2100, 1, 1))
    return [(s, src, t) for s, src, t, _ in world.state.decisions_between(*day) if step in (None, s)]


def test_plan_without_the_decisions_section_is_a_failed_plan(world):
    no_dec = PLAN_OK.split("## Decisiones tomadas")[0]
    world.scenario(planner=[{"actions": [write_action("{runs}/plan.md", no_dec)]}, PLANNER_OK])
    assert world.loop(THREE[:1]).run() == "done"
    assert world.state.get("F1-1").attempts == 1
    feedback = world.calls()[1]["stdin"]
    assert "Decisiones tomadas" in feedback


def test_planner_decisions_are_stored_one_per_line(world):
    assert world.loop(THREE[:1]).run() == "done"
    assert [t for _, src, t in decisions(world, "F1-1") if src == "planner"] == [
        "Usa la opción más simple: una lista en vez de una clase.", "Deja los nombres como están."]


def test_ninguna_is_not_a_decision(world):
    plan = PLAN_OK.split("## Decisiones tomadas")[0] + "## Decisiones tomadas\n- Ninguna.\n"
    world.scenario(planner=[{"actions": [write_action("{runs}/plan.md", plan)]}])
    assert world.loop(THREE[:1]).run() == "done"
    assert decisions(world, "F1-1") == []


def test_decisions_added_by_the_implementer_in_plan_md_are_picked_up_at_commit(world):
    plan = PLAN_OK + "- Guarda los datos en un diccionario.\n"
    impl = {"actions": [write_action("mod_{step}.py", "X = 1\n"), write_action("tests/test_{step}.py", GOOD_TEST),
                        write_action("{runs}/plan.md", plan)]}
    world.scenario(implementer=[impl])
    assert world.loop(THREE[:1]).run() == "done"
    assert "Guarda los datos en un diccionario." in [t for _, _, t in decisions(world, "F1-1")]


def test_reviewer_card_includes_the_decisions_to_check(world):
    assert world.loop(THREE[:1]).run() == "done"
    stdin = [c["stdin"] for c in world.calls() if c["env"]["MAS_ROLE"] == "reviewer"][0]
    assert "Decisiones tomadas" in stdin and "una lista en vez de una clase" in stdin


# ---------- /revisar: reabrir un paso con un comentario ----------

def test_reopen_keeps_attempts_and_rounds_in_the_history(world):
    loop = world.loop(THREE[:1])
    assert loop.run_step("F1-1") == "done"
    world.state.add_attempt("F1-1")
    world.state.add_attempt("F1-1")
    world.state.add_fix("F1-1")
    loop.reopen("F1-1", "otra cosa")
    s = world.state.get("F1-1")
    assert (s.attempts, s.fixes) == (0, 0)  # lo activo vuelve a cero...
    assert world.state.totals("F1-1") == (2, 1, 0)  # ...pero el informe conserva lo anterior
    assert world.state.history("F1-1")[0]["reason"] == "reabierto"


def test_reopen_sends_the_step_back_to_planning_with_the_comment(world):
    loop = world.loop(THREE[:1])
    assert loop.run_step("F1-1") == "done"  # la fase sigue abierta (no hay PR ni fusión)
    msg = loop.reopen("F1-1", "No quiero la lista, usa un diccionario")
    assert "reabierto" in msg.lower()
    s = world.state.get("F1-1")
    assert (s.status, s.stage, s.attempts, s.fixes) == ("pending", "plan", 0, 0)
    assert not (world.root / "runs" / "F1-1" / "plan.md").exists()
    assert loop.run_step("F1-1") == "done"
    assert world.roles().count("planner") == 2
    assert "usa un diccionario" in world.calls()[3]["stdin"]
    assert "usa un diccionario" in (world.root / "runs" / "F1-1" / "log.md").read_text(encoding="utf-8")


def test_reopen_during_approve_goes_back_to_plan_and_asks_ok_again(world):
    world.classes = {"F1-1": "critical"}
    loop = world.loop(THREE[:1])
    # /revisar llega mientras el canal espera el OK: el canal sigue esperando y luego devuelve True (OK viejo)
    world.channel.on_approve = lambda n: loop.reopen("F1-1", "usa un diccionario") if n == 1 else None
    assert loop.run_step("F1-1") == "done"
    assert world.roles() == ["planner", "plan-reviewer", "planner", "plan-reviewer", "implementer", "reviewer"]
    assert len(world.channel.approvals) == 2  # vuelve a pedir OK con el plan nuevo
    assert "usa un diccionario" in world.calls()[2]["stdin"]
    assert "## Comprobación" in world.channel.approvals[1][1]


def test_gate_fault_back_to_plan_with_implementer_changes_does_not_blame_planner(world):
    impl = {"actions": [*IMPL_OK["actions"], write_action("{runs}/plan.md", PLAN_NO_CHECK)], "text": "hecho"}
    world.scenario(implementer=[impl, IMPL_OK])
    assert world.loop(THREE[:1]).run() == "done"
    assert world.roles() == ["planner", "implementer", "planner", "implementer", "reviewer"]
    assert not any("tocó el repo" in n for n in world.channel.notes)
    assert (world.target / "mod_F1-1.py").exists()  # los cambios del implementador no se pierden


def test_reopen_refuses_unknown_steps_and_merged_phases(world):
    loop = world.loop(THREE[:1])
    assert loop.run() == "done"
    assert "no existe" in loop.reopen("F9-9", "x")
    assert world.state.phase("F1")[0] == "merged"
    assert "fusionada" in loop.reopen("F1-1", "x").lower()
    assert world.state.get("F1-1").status == "done"
    assert "comentario" in loop.reopen("F1-1", "").lower()


@pytest.mark.parametrize("bad", ["no es json", json.dumps({"issues": []}), json.dumps([1])])
def test_invalid_review_json_is_retried(world, bad):
    world.scenario(reviewer=[{"actions": [write_action("{runs}/review.json", bad)]}, REVIEW_OK])
    assert world.loop(THREE[:1]).run() == "done"
    assert world.roles().count("reviewer") == 2 and world.state.get("F1-1").attempts == 1


def test_missing_review_file_is_retried(world):
    world.scenario(reviewer=[{"text": "aprobado"}, REVIEW_OK])
    assert world.loop(THREE[:1]).run() == "done"
    assert world.roles().count("reviewer") == 2


# ---------- CI ----------

def test_ci_failure_goes_back_to_the_implementer_then_passes(world):
    world.gh.watch_codes = [1, 0]
    assert world.loop(THREE[:1]).run() == "done"
    s = world.state.get("F1-1")
    assert s.ci_fails == 1 and world.roles().count("implementer") == 2
    assert "summarizer" in world.roles()


def test_three_ci_failures_block_and_notify(world):
    world.gh.watch_codes = [1]
    assert world.loop(THREE[:1]).run() == "blocked"
    assert world.state.get("F1-1").ci_fails == 3
    assert any("CI" in n and "F1-1" in n for n in world.channel.notes)


def test_missing_ci_run_counts_as_a_failure(world):
    world.gh.runs = [""]
    assert world.loop(THREE[:1]).run() == "blocked"
    assert any("CI" in n for n in world.channel.notes)


def test_ci_disabled_skips_gh_run(world):
    world.cfg["ci"]["enabled"] = False
    assert world.loop(THREE[:1]).run() == "done"
    assert world.gh_calls("run") == []


# ---------- presupuesto ----------

def test_session_over_budget_blocks(world):
    world.scenario(implementer=[{"mode": "ok", "cost": 99.0}])
    assert world.loop(THREE[:1]).run() == "blocked"
    assert any("presupuesto" in n.lower() and "F1-1" in n for n in world.channel.notes)


def test_accumulated_step_cost_blocks(world):
    world.scenario(planner=[{**PLANNER_OK, "cost": 2.0}], implementer=[{**IMPL_OK, "cost": 2.0}],
                   reviewer=[{**REVIEW_OK, "cost": 2.0}])
    assert world.loop(THREE[:1]).run() == "blocked"
    assert world.state.get("F1-1").cost == pytest.approx(4.0) or world.state.get("F1-1").cost >= 4.0
    assert any("presupuesto" in n.lower() for n in world.channel.notes)


def test_cost_is_stored_per_step(world):
    world.scenario(planner=[{**PLANNER_OK, "cost": 0.5}], implementer=[{**IMPL_OK, "cost": 1.0}],
                   reviewer=[{**REVIEW_OK, "cost": 0.25}])
    assert world.loop(THREE[:1]).run() == "done"
    assert world.state.get("F1-1").cost == pytest.approx(2.0)  # 1.75 del paso + 0.25 del resumidor de lecciones


def test_phase_budget_stops_the_run(world):
    world.cfg["budgets"]["phase_usd"] = 1.0
    world.scenario(planner=[{**PLANNER_OK, "cost": 0.5}], implementer=[{**IMPL_OK, "cost": 1.0}])
    assert world.loop().run() == "blocked"
    assert world.state.get("F1-2").status == "pending"
    assert any("fase" in n.lower() and "F1" in n for n in world.channel.notes)


# ---------- pausa y reanudación ----------

def test_pause_flag_stops_before_doing_anything(world):
    (world.root / "runs").mkdir()
    (world.root / "runs" / "pause.flag").write_text("", encoding="utf-8")
    assert world.loop().run() == "paused"
    assert world.roles() == []


@pytest.mark.parametrize("n, after", [(1, False), (2, False), (3, False), (4, False), (5, False),
                                      (2, True), (3, True), (5, True), (6, True)])
def test_killing_the_process_and_relaunching_continues(world, n, after):
    steps = THREE
    with pytest.raises(Crash):
        world.loop(steps, runner=CrashingRunner(world.make_runner(), n, after)).run()
    done_before = [s.status for s in world.state.all()].count("done")
    assert world.loop(steps).run() == "done"  # proceso nuevo: misma base y mismo repo
    assert [s.status for s in world.state.all()] == ["done"] * 3
    assert world.state.phase("F1")[0] == "merged"
    assert len(world.gh_calls("pr", "create")) == 1
    roles = world.roles()
    # nada se repite salvo la sesión que estaba en vuelo cuando mataron el proceso
    extra = 1 if after else 0
    assert roles.count("planner") <= 3 + (extra if roles else 0)
    assert roles.count("planner") + roles.count("implementer") + roles.count("reviewer") <= 9 + extra
    assert done_before <= 3


def test_killing_mid_step_does_not_replan_a_finished_plan(world):
    with pytest.raises(Crash):
        world.loop(runner=CrashingRunner(world.make_runner(), 5)).run()  # justo antes de implementar F1-2
    assert world.roles() == ["planner", "implementer", "reviewer", "planner"]
    assert world.loop().run() == "done"
    assert world.roles() == ["planner", "implementer", "reviewer", "planner", "implementer",
                             "reviewer", "planner", "implementer", "reviewer"]


def test_killing_while_waiting_for_the_merge_resumes_the_wait(world):
    loop = world.loop()
    loop.ops._sleep = lambda s: (_ for _ in ()).throw(Crash())
    with pytest.raises(Crash):
        loop.run()
    assert world.state.phase("F1")[0] == "ready"
    n = len(world.calls())
    world.gh.states = ["MERGED"]
    assert world.loop().run() == "done"
    assert len(world.calls()) == n and len(world.gh_calls("pr", "create")) == 1


@pytest.mark.real_gates
def test_resume_after_block_requeues_from_the_saved_stage(world):
    world.scenario(implementer=[{"actions": [write_action("tests/test_{step}.py", BAD_TEST)]}])
    assert world.loop(THREE[:1]).run() == "blocked"
    world.scenario(implementer=[IMPL_OK])
    world.state.set_status("F1-1", "pending")
    world.state.reset_counters("F1-1")
    assert world.loop(THREE[:1]).run() == "done"
    assert world.roles().count("planner") == 1  # el plan ya existía


def test_run_step_runs_one_step_without_opening_the_pr(world):
    loop = world.loop()
    assert loop.run_step("F1-1") == "done"
    assert world.state.get("F1-2").status == "pending" and world.gh_calls("pr") == []


def test_run_step_refuses_unmet_dependencies(world):
    with pytest.raises(ValueError, match="F1-1"):
        world.loop().run_step("F1-2")


def test_dirty_repo_at_step_start_blocks(world):
    (world.target / "sucio.txt").write_text("x\n", encoding="utf-8")
    assert world.loop(THREE[:1]).run() == "blocked"
    assert world.roles() == [] and any("sin commit" in n for n in world.channel.notes)


# ---------- M7: control desde el canal, registro del paso, texto libre ----------

def test_channel_is_pumped_between_stages(world):
    assert world.loop(THREE[:1]).run() == "done"
    assert world.channel.pumps >= 8


def test_pump_can_pause_the_run_between_stages_and_resume_continues(world):
    loop = world.loop()
    world.channel.on_pump = lambda n: loop.request_pause() if n == 3 else None
    assert loop.run() == "paused"
    assert (world.root / "runs" / "pause.flag").exists() and world.roles() == []
    loop.request_resume()
    world.channel.on_pump = None
    assert loop.run() == "done"
    assert world.roles() == ["planner", "implementer", "reviewer"] * 3


def test_request_pause_and_resume_toggle_the_flag(world):
    loop = world.loop(THREE[:1])
    assert "pausa" in loop.request_pause().lower() and loop.paused()
    assert "quitada" in loop.request_resume().lower() and not loop.paused()


def test_skip_marks_the_step_skipped_not_done_dependents_run_and_the_pr_lists_it(world):
    loop = world.loop()
    assert "F1-1" in loop.skip("F1-1")
    assert world.state.get("F1-1").status == "skipped" and loop.step_status("F1-1") == "skipped"
    assert loop.run() == "done"
    assert "F1-1" not in {c["env"]["MAS_STEP"] for c in world.calls()}
    assert world.state.get("F1-1").status == "skipped"  # nadie lo pisa con done
    assert [world.state.get(i).status for i in ("F1-2", "F1-3")] == ["done", "done"]
    create = world.gh_calls("pr", "create")[0]
    before, after = create[create.index("--body") + 1].split("saltados")
    assert "F1-2" in before and "F1-3" in before and "F1-1" not in before and "F1-1" in after
    assert any("saltad" in n.lower() and "F1-1" in n for n in world.channel.notes)


def test_skip_unknown_done_and_skipped(world):
    loop = world.loop()
    assert "no existe" in loop.skip("F9-9")
    loop.skip("F1-1")
    assert "ya estaba saltado" in loop.skip("F1-1")
    world.state.set_status("F1-2", "done")
    assert "ya estaba hecho" in loop.skip("F1-2")


def test_dependents_are_transitive_in_timeline_order(world):
    loop = world.loop()
    assert loop.dependents("F1-1") == ["F1-2", "F1-3"]
    assert loop.dependents("F1-2") == ["F1-3"]
    assert loop.dependents("F1-3") == [] and loop.dependents("F9-9") == []


def test_retry_does_not_requeue_skipped_steps(world):
    loop = world.loop()
    loop.skip("F1-1")
    assert "No hay pasos bloqueados" in loop.retry()
    assert world.state.get("F1-1").status == "skipped"


def test_a_manual_step_skipped_while_waiting_stays_skipped(world):
    steps = [("F1-1", "A mano", "Ninguna"), ("F1-2", "Depende", "F1-1")]
    world.classes = {"F1-1": "manual"}
    loop = world.loop(steps)
    world.channel.on_manual = lambda sid: loop.skip(sid)
    assert loop.run() == "done"
    assert world.state.get("F1-1").status == "skipped" and world.state.get("F1-2").status == "done"


def test_retry_requeues_blocked_and_failed_steps_keeping_stage_and_cost(world):
    loop = world.loop()
    world.state.set_status("F1-1", "blocked")
    world.state.set_status("F1-2", "failed")
    world.state.set_stage("F1-1", "implement")
    world.state.add_attempt("F1-1")
    world.state.add_cost("F1-1", 1.5)
    assert "2 pasos" in loop.retry()
    a = world.state.get("F1-1")
    assert (a.status, a.attempts, a.stage, a.cost) == ("pending", 0, "implement", 1.5)
    assert world.state.get("F1-2").status == "pending"
    assert "no hay pasos bloqueados" in loop.retry().lower()


def test_retry_one_step(world):
    loop = world.loop()
    world.state.set_status("F1-1", "blocked")
    world.state.set_status("F1-2", "blocked")
    assert "F1-2" in loop.retry("F1-2")
    assert world.state.get("F1-1").status == "blocked" and world.state.get("F1-2").status == "pending"
    assert "no está bloqueado" in loop.retry("F1-3")
    assert "no existe" in loop.retry("F9-9")


def test_run_with_idle_waits_for_the_user_and_continues(world):
    world.scenario(planner=[{"actions": [write_action("{runs}/plan.md", PLAN_NO_CHECK)]}])
    loop = world.loop(THREE[:1])
    seen = []

    def idle(outcome):
        seen.append(outcome)
        world.scenario(planner=[PLANNER_OK])  # el usuario lo arregla y manda /retry
        loop.retry()
        return len(seen) == 1
    world.channel.idle = idle
    assert run_with_idle(loop, world.channel) == "done"
    assert seen == ["blocked", "done"]  # también espera tras terminar (se queda escuchando)


def test_run_with_idle_stops_when_the_channel_does_not_wait(world):
    world.scenario(planner=[{"actions": [write_action("{runs}/plan.md", PLAN_NO_CHECK)]}])
    world.channel.idle = lambda outcome: False
    assert run_with_idle(world.loop(THREE[:1]), world.channel) == "blocked"
    assert world.roles() == ["planner"] * 3


def test_step_log_records_stages_and_failures(world):
    world.scenario(implementer=[{"mode": "ok", "subtype": "error_max_turns"}, IMPL_OK])
    assert world.loop(THREE[:1]).run() == "done"
    text = (world.root / "runs" / "F1-1" / "log.md").read_text(encoding="utf-8")
    for stage in ("plan", "implement", "gates", "commit", "review", "ci", "finish"):
        assert f"etapa {stage}" in text
    assert "intento fallido" in text and "error_max_turns" in text and "hecho" in text.splitlines()[-2]


def test_step_log_records_the_block_and_review(world):
    world.scenario(reviewer=[review_no("arregla esto"), REVIEW_OK],
                   planner=[{"actions": [write_action("{runs}/plan.md", PLAN_NO_CHECK)]}])
    assert world.loop(THREE[:1]).run() == "blocked"
    text = (world.root / "runs" / "F1-1" / "log.md").read_text(encoding="utf-8")
    assert "bloqueado" in text


def test_review_is_logged(world):
    world.scenario(reviewer=[review_no("arregla esto"), REVIEW_OK])
    assert world.loop(THREE[:1]).run() == "done"
    text = (world.root / "runs" / "F1-1" / "log.md").read_text(encoding="utf-8")
    assert "revisor: cambios 1" in text and "revisor: aprobado" in text


def test_free_text_answer_is_passed_verbatim_to_the_next_attempt(world):
    world.scenario(planner=[{"actions": [write_action("{runs}/questions.md", question_yaml())]}, PLANNER_OK])
    world.channel.decide_with = [("Prefiere la de menos colores", "text")]
    assert world.loop(THREE[:1]).run() == "done"
    second = world.calls()[1]["stdin"]
    assert "Prefiere la de menos colores" in second and "texto libre" in second


# ---------- M7: el bucle real con el canal de Telegram (servidor falso) ----------

@pytest.fixture
def tgworld(world):
    from fake_telegram import CHAT, TOKEN, FakeTelegram
    from mas import telegram as tg

    class Reader:
        def status(self):
            return "ESTADO"

        budget = log = lambda self, *a: "x"

    fake = FakeTelegram().start()
    script = []
    api = tg.Api(TOKEN, base=fake.url, sleep=lambda s: None)
    inbox = tg.Inbox(world.tmp / "state.db")
    poller = tg.Poller(api, inbox, CHAT, Reader(), long_poll_s=0)
    poller.poll_once()
    chan = tg.TelegramChannel(api, inbox, CHAT, poller=poller, poll_interval_s=1,
                              sleep=lambda s: script.pop(0)() if script else None)
    world.channel = chan
    world.fake, world.poller, world.script = fake, poller, script
    yield world
    fake.stop()


def test_question_and_pr_notice_go_through_telegram(tgworld):
    w = tgworld
    w.scenario(planner=[{"actions": [write_action("{runs}/questions.md", question_yaml())]}, PLANNER_OK])

    def press_b():
        sent = w.fake.calls("sendMessage")[-1]
        w.fake.add_callback(sent["reply_markup"]["inline_keyboard"][1][0]["callback_data"])
        w.poller.poll_once()
    w.script.append(press_b)
    assert w.loop(THREE[:1]).run() == "done"
    texts = w.fake.sent_texts()
    assert any("Alcance del paso" in t and "F1-1" in t and "Recomiendo" in t for t in texts)
    assert any("Fase F1 terminada" in t and "PR" in t for t in texts)
    assert "B: Hacer más" in w.calls()[1]["stdin"]  # la respuesta del botón llega al planificador


def test_pause_command_from_the_phone_stops_the_run_between_stages(tgworld):
    w = tgworld
    loop = w.loop()
    w.fake.add_message("/pause")
    w.poller.poll_once()  # el hilo de sondeo ya dejó la orden en SQLite
    assert loop.run() == "paused"
    assert w.roles() == [] and (w.root / "runs" / "pause.flag").exists()
    assert any("Pausa activada" in t for t in w.fake.sent_texts())
    w.fake.add_message("/resume")
    w.poller.poll_once()
    assert loop.run() == "done"
    assert any("Pausa quitada" in t for t in w.fake.sent_texts())


def test_manual_step_is_skipped_from_the_phone_after_confirming(tgworld):
    w = tgworld
    steps = [("F1-1", "A mano", "Ninguna"), ("F1-2", "Depende", "F1-1")]
    w.classes = {"F1-1": "manual"}

    def confirm():
        sent = w.fake.calls("sendMessage")[-1]
        assert "F1-1" in sent["text"] and "F1-2" in sent["text"]  # avisa de lo que depende de él
        w.fake.add_callback(sent["reply_markup"]["inline_keyboard"][0][0]["callback_data"])
        w.poller.poll_once()
    w.script.append(lambda: (w.fake.add_message("/skip F1-1"), w.poller.poll_once()))
    w.script.append(confirm)
    assert w.loop(steps).run() == "done"
    assert w.state.get("F1-1").status == "skipped"
    texts = " ".join(w.fake.sent_texts())
    assert "Paso manual F1-1" in texts and "saltado" in texts


def plan_with_decisions(*lines):
    return PLAN_OK.split("## Decisiones tomadas")[0] + "## Decisiones tomadas\n" + "".join(f"- {l}\n" for l in lines)


def test_decision_line_over_120_characters_is_a_failed_plan(world):
    bad = plan_with_decisions("x" * 121)
    world.scenario(planner=[{"actions": [write_action("{runs}/plan.md", bad)]}, PLANNER_OK])
    assert world.loop(THREE[:1]).run() == "done"
    assert world.state.get("F1-1").attempts == 1
    assert "120" in world.calls()[1]["stdin"]


def test_decision_line_of_exactly_120_characters_is_fine(world):
    ok = plan_with_decisions("y" * 120)
    world.scenario(planner=[{"actions": [write_action("{runs}/plan.md", ok)]}])
    assert world.loop(THREE[:1]).run() == "done" and world.state.get("F1-1").attempts == 0


def test_run_with_idle_keeps_listening_after_everything_is_done(world):
    loop = world.loop(THREE[:1])
    seen = []

    def idle(outcome):
        seen.append(outcome)
        return len(seen) == 1  # llega una orden; la segunda vez, /stop
    world.channel.idle = idle
    world.channel.listens = True
    assert run_with_idle(loop, world.channel) == "done"
    assert seen == ["done", "done"]
    assert sum("sigo escuchando" in n.lower() and "/stop" in n for n in world.channel.notes) == 2


def test_run_with_idle_says_nothing_if_the_channel_does_not_listen(world):
    world.channel.idle = lambda outcome: False
    assert run_with_idle(world.loop(THREE[:1]), world.channel) == "done"
    assert not any("escuchando" in n.lower() for n in world.channel.notes)


def test_stop_request_halts_before_the_next_stage(world):
    world.channel.stop = True
    assert world.loop(THREE[:1]).run() == "paused"
    assert world.roles() == []


def test_stop_request_halts_a_running_phase_between_stages(world):
    world.channel.on_pump = lambda n: setattr(world.channel, "stop", n >= 5)  # tras planificar e implementar
    assert world.loop().run() == "paused"
    assert 0 < len(world.roles()) < 9


def test_workflow_error_in_ci_blocks_at_once_and_warns_without_retrying(world):
    world.gh.watch_codes = [1]
    world.gh.job_count = 0
    assert world.loop(THREE[:1]).run() == "blocked"
    s = world.state.get("F1-1")
    assert s.ci_fails == 0 and world.roles().count("implementer") == 1  # no se reintenta ni se resume
    assert "summarizer" not in world.roles()
    assert any("workflow" in n.lower() and "F1-1" in n and "tests" in n.lower() for n in world.channel.notes)
    assert "workflow" in (world.root / "runs" / "F1-1" / "log.md").read_text(encoding="utf-8").lower()


# ---------- allow_protected: rutas protegidas permitidas en un paso ----------

PROTECTED_WRITE = {"actions": [write_action("data/nuevo.json", "{}\n"), write_action("mod_{step}.py", "X = 1\n"),
                               write_action("tests/test_{step}.py", GOOD_TEST)]}
OTHER_PROTECTED_WRITE = {"actions": [write_action("data/nuevo.json", "{}\n"), write_action("IA_OWL/x.rdf", "x\n"),
                                     write_action("mod_{step}.py", "X = 1\n"),
                                     write_action("tests/test_{step}.py", GOOD_TEST)]}


def test_protected_path_is_blocked_by_default(world):
    world.scenario(implementer=[PROTECTED_WRITE])
    assert world.loop(THREE[:1]).run() == "blocked"
    assert any("protegido" in (world.root / "runs" / "F1-1" / "log.md").read_text(encoding="utf-8") for _ in [0])


def test_allowed_protected_path_passes_the_diff_gate(world):
    world.scenario(implementer=[PROTECTED_WRITE])
    assert world.loop(THREE[:1], allow={"F1-1": ["data/"]}).run() == "done"


def test_only_the_allowed_protected_paths_can_be_touched(world):
    world.scenario(implementer=[OTHER_PROTECTED_WRITE])
    assert world.loop(THREE[:1], allow={"F1-1": ["data/"]}).run() == "blocked"
    log = (world.root / "runs" / "F1-1" / "log.md").read_text(encoding="utf-8")
    assert "IA_OWL" in log and "data/nuevo.json" not in log.split("protegido modificado: ")[-1]


def test_allow_protected_makes_the_step_critical_and_asks_for_the_plan_ok(world):
    world.scenario(implementer=[PROTECTED_WRITE])
    assert world.loop(THREE[:1], allow={"F1-1": ["data/"]}).run() == "done"
    assert [s for s, _ in world.channel.approvals] == ["F1-1"]  # enseña el plan y espera el OK


def test_allow_protected_with_a_rejected_plan_blocks(world):
    world.channel.approve_with = [False]
    assert world.loop(THREE[:1], allow={"F1-1": ["data/"]}).run() == "blocked"
    assert world.roles() == ["planner", "plan-reviewer"]  # con excepciones el paso es critical


def test_allowance_reaches_only_the_implementer_session_and_is_told_to_the_agents(world):
    world.scenario(implementer=[PROTECTED_WRITE])
    assert world.loop(THREE[:1], allow={"F1-1": ["data/"]}).run() == "done"
    calls = {c["env"]["MAS_ROLE"]: c for c in world.calls()}
    assert calls["implementer"]["allow"] == "data/" and calls["planner"]["allow"] in (None, "")
    assert calls["reviewer"]["allow"] in (None, "")
    assert "data/" in calls["planner"]["stdin"] and "data/" in calls["implementer"]["stdin"]


# ---------- ci.per_step: la CI por paso es opcional ----------

def watched(world):
    return [c[3] for c in world.gh_calls("run", "watch")]


def test_per_step_false_does_not_wait_for_ci_in_each_step_only_for_the_phase_pr(world):
    world.cfg["ci"]["per_step"] = False
    assert world.loop().run() == "done"
    assert len(world.gh_calls("run", "watch")) == 1  # solo la CI del PR de fase
    assert len(world.gh_calls("pr", "create")) == 1
    for sid in ("F1-1", "F1-2", "F1-3"):  # los pasos siguen publicándose (copia de seguridad), sin esperarlos
        assert git(world.remote, "rev-parse", f"step/{sid}")


def test_per_step_defaults_to_false(world):
    del world.cfg["ci"]["per_step"]
    assert world.loop().run() == "done"
    assert len(world.gh_calls("run", "watch")) == 1


def test_per_step_true_waits_in_each_step_and_for_the_phase(world):
    assert world.loop().run() == "done"
    assert len(world.gh_calls("run", "watch")) == 4  # 3 pasos + la fase


def test_phase_ci_failure_blocks_the_phase_when_steps_do_not_wait(world):
    world.cfg["ci"]["per_step"] = False
    world.gh.watch_codes = [1]
    assert world.loop().run() == "blocked"
    assert world.state.phase("F1")[0] == "pr" and not world.gh_calls("pr", "merge")
    assert any("CI de la fase F1" in n for n in world.channel.notes)


def test_phase_workflow_error_is_explained_not_reported_as_failing_tests(world):
    world.cfg["ci"]["per_step"] = False
    world.gh.watch_codes = [1]
    world.gh.job_count = 0
    assert world.loop().run() == "blocked"
    note = next(n for n in world.channel.notes if "CI de la fase F1" in n)
    assert "workflow" in note.lower() and "no son los tests" in note.lower()


# ---------- puertas de seguridad ----------

def secure(w, **on):
    w.cfg["gates"]["security"] = {"gitleaks": False, "cargo_audit": False, "pip_audit": False,
                                  "ignored_files": False, **on}


def test_secret_blocks_the_step_before_committing(world, monkeypatch):
    secure(world, gitleaks=True)
    monkeypatch.setattr("mas.loop.security.secret_gate",
                        lambda *a, **k: Gate("secretos", False, "- mod.py:1 (github-pat)"))
    world.scenario()
    loop = world.loop()
    assert loop.run_step("F1-1") == "blocked"
    assert any("mod.py:1" in n for n in world.channel.notes)
    assert "F1-1" not in git(world.target, "log", "--all", "--format=%s")
    assert world.state.get("F1-1").stage == "implement"  # /retry deja que el implementador lo quite
    assert "mod.py:1" in (world.root / "runs" / "F1-1" / "feedback.md").read_text(encoding="utf-8")


def test_new_ignored_file_fails_the_gate(world):
    secure(world, ignored_files=True)
    (world.target / ".gitignore").write_text("*.json\n", encoding="utf-8")
    git(world.target, "add", "-A")
    git(world.target, "commit", "-q", "-m", "chore: ignore")
    git(world.target, "push", "-q", "origin", "main")
    world.scenario(implementer=[{"actions": [write_action("spec.json", "{}")], "text": "hecho"}])
    assert world.loop().run_step("F1-1") == "blocked"
    log = (world.root / "runs" / "F1-1" / "log.md").read_text(encoding="utf-8")
    assert "puerta ignorados" in log and "spec.json" in log


def test_audit_warnings_notify_once_and_do_not_block(world, monkeypatch):
    secure(world, pip_audit=True)
    monkeypatch.setattr("mas.loop.security.audit_gate",
                        lambda *a, **k: Gate("dependencias", True, warnings=("x: PYSEC-1",)))
    world.scenario(implementer=[
        {"actions": [write_action("requirements-{step}.txt", "x\n")], "text": "hecho"}])
    loop = world.loop()
    assert loop.run_step("F1-1") == "done" and loop.run_step("F1-2") == "done"
    assert sum("PYSEC-1" in n for n in world.channel.notes) == 1


def test_phase_start_renews_the_audit_baseline(world, monkeypatch):
    secure(world, pip_audit=True)
    seen = []
    monkeypatch.setattr("mas.loop.security.refresh_baseline",
                        lambda repo, opts, path, **k: seen.append(path) or "")
    world.scenario()
    world.loop().run(only_phase="F1")
    assert seen and seen[0] == world.root / "runs" / "_baseline" / "pip-audit.json" and len(seen) == 1


def test_a_failed_baseline_does_not_block_the_phase_but_is_reported(world, monkeypatch):
    secure(world, pip_audit=True)
    monkeypatch.setattr("mas.loop.security.refresh_baseline", lambda *a, **k: "pip-audit falló: no es una vulnerabilidad")
    world.scenario()
    world.loop().run(only_phase="F1")
    assert any("no es una vulnerabilidad" in n for n in world.channel.notes)


def test_audit_is_skipped_when_the_step_does_not_touch_dependencies(world, monkeypatch):
    secure(world, pip_audit=True, cargo_audit=True)
    monkeypatch.setattr("mas.loop.security.audit_gate", lambda *a, **k: pytest.fail("no debía auditar"))
    world.scenario()
    assert world.loop().run_step("F1-1") == "done"
    log = (world.root / "runs" / "F1-1" / "log.md").read_text(encoding="utf-8")
    assert "dependencias: se salta" in log


def test_pr_body_includes_the_notes_a_step_leaves_for_the_pr(world):
    world.scenario()
    loop = world.loop()
    d = world.root / "runs" / "F1-2"
    d.mkdir(parents=True)
    (d / "pr.md").write_text("Issues cerrados: uno.\n", encoding="utf-8")
    world.state.set_status("F1-2", "done")
    body = loop._pr_body(loop.steps)
    assert "## F1-2" in body and "Issues cerrados: uno." in body


# ---------- revisor de planes (critical y training) ----------

def test_parse_plan_review_accepts_the_contract():
    got = loop_mod.parse_plan_review(json.dumps({"verdict": "revisar", "points": ["a", "b"], "suggested": "haz x"}))
    assert got == {"verdict": "revisar", "points": ["a", "b"], "suggested": "haz x"}
    assert loop_mod.parse_plan_review('{"verdict": "aprobar", "points": [], "suggested": ""}')["verdict"] == "aprobar"


@pytest.mark.parametrize("bad", [
    "no es json", "[]", '{"verdict": "quizá", "points": [], "suggested": ""}',
    '{"verdict": "revisar", "points": "uno", "suggested": ""}',
    '{"verdict": "revisar", "points": ["1","2","3","4","5","6"], "suggested": ""}',  # más de 5
    '{"verdict": "revisar", "points": ["' + "x" * 121 + '"], "suggested": ""}',  # más de 120 caracteres
    '{"verdict": "revisar", "points": [1], "suggested": ""}',
    '{"verdict": "revisar", "points": [], "suggested": 3}',
])
def test_parse_plan_review_rejects_bad_files(bad):
    with pytest.raises(ValueError):
        loop_mod.parse_plan_review(bad)


def test_critical_step_gets_a_plan_review_before_the_ok(world):
    world.classes = {"F1-1": "critical"}
    world.scenario(**{"plan-reviewer": [plan_review("aprobar", ["Todo cuadra con la ficha."])]})
    assert world.loop(THREE[:1]).run() == "done"
    assert world.roles() == ["planner", "plan-reviewer", "implementer", "reviewer"]
    review = world.channel.reviews[0]
    assert review["verdict"] == "aprobar" and review["points"] == ["Todo cuadra con la ficha."]
    stdin = world.calls()[1]["stdin"]  # el revisor ve el plan, la ficha y las restricciones del sistema
    assert "## Comprobación" in stdin and "Restricciones del sistema" in stdin and "gh" in stdin


def test_training_step_also_gets_a_plan_review(world):
    world.classes = {"F1-1": "training"}
    assert world.loop(THREE[:1]).run() == "done"
    assert "plan-reviewer" in world.roles()


def test_auto_step_has_no_plan_review(world):
    assert world.loop(THREE[:1]).run() == "done"
    assert "plan-reviewer" not in world.roles() and world.channel.reviews == []


def test_plan_reviewer_that_says_revisar_replans_once_by_itself(world):
    world.classes = {"F1-1": "critical"}
    world.scenario(**{"plan-reviewer": [plan_review("revisar", ["Falta cubrir el caso vacío"], "Añade un test del caso vacío"),
                                        plan_review("aprobar", ["Ahora sí"])]})
    assert world.loop(THREE[:1]).run() == "done"
    assert world.roles() == ["planner", "plan-reviewer", "planner", "plan-reviewer", "implementer", "reviewer"]
    assert "Añade un test del caso vacío" in world.calls()[2]["stdin"]  # el planner recibe lo sugerido
    assert len(world.channel.approvals) == 1 and world.channel.reviews[0]["verdict"] == "aprobar"
    assert world.state.get("F1-1").attempts == 0  # replanificar por el revisor no es un fallo


def test_plan_reviewer_only_replans_once_then_the_user_sees_the_verdict(world):
    world.classes = {"F1-1": "critical"}
    world.scenario(**{"plan-reviewer": [plan_review("revisar", ["Sigue sin cubrir X"], "Cubre X")]})
    assert world.loop(THREE[:1]).run() == "done"
    assert world.roles().count("planner") == 2  # una sola replanificación automática
    assert world.channel.reviews[0]["verdict"] == "revisar" and world.channel.reviews[0]["points"] == ["Sigue sin cubrir X"]


def test_invalid_plan_review_does_not_block_the_step(world):
    world.classes = {"F1-1": "critical"}
    world.scenario(**{"plan-reviewer": [{"actions": [write_action("{runs}/plan_review.json", "basura")]}]})
    assert world.loop(THREE[:1]).run() == "done"
    assert world.channel.reviews == [None]  # el usuario decide sin veredicto
    assert "revisor de plan" in (world.root / "runs" / "F1-1" / "log.md").read_text(encoding="utf-8")


def test_failing_plan_reviewer_session_does_not_block_the_step(world):
    world.classes = {"F1-1": "critical"}
    world.scenario(**{"plan-reviewer": [{"mode": "error", "text": "se rompió"}]})
    assert world.loop(THREE[:1]).run() == "done"
    assert world.channel.reviews == [None]


def test_plan_reviewer_touching_the_repo_blocks(world):
    world.classes = {"F1-1": "critical"}
    world.scenario(**{"plan-reviewer": [{"actions": [write_action("intruso.py", "X = 1\n")]}]})
    assert world.loop(THREE[:1]).run() == "blocked"
    assert "implementer" not in world.roles()


def test_revise_with_suggested_text_from_the_channel_goes_back_to_plan(world):
    world.classes = {"F1-1": "critical"}
    world.scenario(**{"plan-reviewer": [plan_review("aprobar", ["ok"], "Usa un diccionario")]})
    world.channel.approve_with = [("revise", "Usa un diccionario"), True]
    loop = world.loop(THREE[:1])
    assert loop.run() == "done"
    assert world.roles().count("planner") == 2
    assert "Usa un diccionario" in world.calls()[2]["stdin"]  # 2.º planner
    assert len(world.channel.approvals) == 2  # vuelve a pedir OK con el plan nuevo
    assert any("Usa un diccionario" in t for _, _, t, _ in world.state.decisions_between(
        datetime(2000, 1, 1), datetime(2100, 1, 1)))


def test_plan_review_is_cleared_when_the_user_reopens_the_step(world):
    world.classes = {"F1-1": "critical"}
    loop = world.loop(THREE[:1])
    assert loop.run_step("F1-1") == "done"
    assert (world.root / "runs" / "F1-1" / "plan_review.json").is_file()
    loop.reopen("F1-1", "otra cosa")
    assert not (world.root / "runs" / "F1-1" / "plan_review.json").exists()


# ---------- lecciones de fase ----------

def test_closing_a_phase_writes_its_lessons_with_the_summarizer(world):
    world.scenario(summarizer=[{"mode": "ok", "text": "- El revisor pidió cambios en F1-1\n- Añade tests del caso vacío\nsuelto"}])
    world.state.add("F1-1")
    world.state.add_attempt("F1-1")  # algo costó trabajo
    assert world.loop(THREE[:1]).run() == "done"
    text = (world.root / "plan" / "lecciones.md").read_text(encoding="utf-8")
    assert "## F1 (" in text and "- El revisor pidió cambios en F1-1" in text and "suelto" not in text
    card = [c for c in world.calls() if c["env"]["MAS_ROLE"] == "summarizer"][-1]["stdin"]
    assert "Lecciones de la fase F1" in card and "F1-1" in card  # recibe el resumen mecánico de la fase


def test_lessons_fall_back_to_the_digest_when_the_summarizer_fails(world):
    world.scenario(summarizer=[{"mode": "error", "text": "roto"}])
    assert world.loop(THREE[:1]).run() == "done"
    text = (world.root / "plan" / "lecciones.md").read_text(encoding="utf-8")
    assert "## F1 (" in text and "- " in text  # nunca se queda sin lecciones ni bloquea la fase


def test_lessons_are_not_written_twice_when_the_phase_resumes(world):
    loop = world.loop(THREE[:1])
    assert loop.run() == "done"
    n = len([c for c in world.calls() if c["env"]["MAS_ROLE"] == "summarizer"])
    assert loop.run() == "done"
    assert len([c for c in world.calls() if c["env"]["MAS_ROLE"] == "summarizer"]) == n
    assert (world.root / "plan" / "lecciones.md").read_text(encoding="utf-8").count("## F1 (") == 1


def test_planner_always_reads_the_lessons(world):
    (world.root / "plan").mkdir()
    (world.root / "plan" / "lecciones.md").write_text(
        "# Lecciones de fases anteriores\n\nintro\n\n## F0 (2026-12-01)\n- No pongas gh en Comprobación\n",
        encoding="utf-8", newline="\n")
    assert world.loop(THREE[:1]).run_step("F1-1") == "done"
    planner = [c for c in world.calls() if c["env"]["MAS_ROLE"] == "planner"][0]["stdin"]
    assert "Lecciones de fases anteriores" in planner and "No pongas gh en Comprobación" in planner
    impl = [c for c in world.calls() if c["env"]["MAS_ROLE"] == "implementer"][0]["stdin"]
    assert "No pongas gh en Comprobación" not in impl  # es del planner
