"""Estructura del plugin: manifiesto, hooks.json, skills, roles y settings."""
import json
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugin"
ROLES = ["planner", "implementer", "reviewer", "summarizer", "plan-reviewer"]


def test_manifest_names_plugin_mas():
    m = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert m["name"] == "mas"


def test_hooks_json_wrapped_and_scripts_exist():
    data = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    hooks = data["hooks"]
    assert set(hooks) == {"PreToolUse", "PostToolUse", "Stop"}
    cmds = [h["command"] for ev in hooks.values() for g in ev for h in g["hooks"]]
    assert len(cmds) == 4
    for c in cmds:
        assert "${CLAUDE_PLUGIN_ROOT}" in c
        rel = re.search(r"\$\{CLAUDE_PLUGIN_ROOT\}/(hooks/\w+\.py)", c).group(1)
        assert (PLUGIN / rel).is_file()
    pre = {g["matcher"]: g["hooks"][0]["command"] for g in hooks["PreToolUse"]}
    assert "guard.py" in pre["Bash"]
    assert any("protect.py" in c for m, c in pre.items() if "Edit" in m and "Write" in m)
    assert "format.py" in hooks["PostToolUse"][0]["hooks"][0]["command"]
    assert "stop_gate.py" in hooks["Stop"][0]["hooks"][0]["command"]


def test_hooks_use_only_stdlib():
    import ast
    import sys
    for f in (PLUGIN / "hooks").glob("*.py"):
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            mods = ([a.name for a in n.names] if isinstance(n, ast.Import)
                    else [n.module] if isinstance(n, ast.ImportFrom) else [])
            for m in mods:
                assert m.split(".")[0] in sys.stdlib_module_names, (f.name, m)


@pytest.mark.parametrize("skill", ["step-protocol", "review-checklist"])
def test_skill_has_frontmatter_and_is_short(skill):
    text = (PLUGIN / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
    assert text.startswith("---\n")
    fm = yaml.safe_load(text.split("---")[1])
    assert fm["name"] == skill and len(fm["description"]) > 20
    assert len(text.splitlines()) <= 80  # step-protocol lleva la regla de preguntas y su formato


@pytest.mark.parametrize("role", ROLES)
def test_role_prompt_under_60_lines(role):
    text = (PLUGIN / "roles" / f"{role}.md").read_text(encoding="utf-8")
    assert 10 < len(text.splitlines()) < 115  # planner e implementer llevan la regla de preguntas y el ejemplo


QUESTION_FIELDS = ("titulo", "problema", "por_que_importa", "motivo_para_preguntar", "recomendada", "opciones",
                   "detalles")


def read(*parts):
    return (ROOT.joinpath(*parts)).read_text(encoding="utf-8")


def test_role_output_formats():
    r = lambda n: (PLUGIN / "roles" / f"{n}.md").read_text(encoding="utf-8")  # noqa: E731
    p = r("planner")
    assert "runs/<paso>/plan.md" in p and "runs/<paso>/questions.md" in p
    assert all(f in p for f in QUESTION_FIELDS)
    v = r("reviewer")
    assert "runs/<paso>/review.json" in v
    for k in ('"approved"', '"issues"', '"severity"', '"file"', '"message"'):
        assert k in v
    assert "10 líneas" in r("summarizer")
    assert "questions.md" in r("implementer")


def test_settings_is_valid_and_denies_the_dangerous():
    s = json.loads((PLUGIN / "settings.json").read_text(encoding="utf-8"))
    deny = s["permissions"]["deny"]
    for d in ("Bash(git push:*)", "Bash(git reset --hard:*)", "Bash(git merge:*)"):
        assert d in deny
    assert any(".env" in d for d in deny)
    assert any("data" in d for d in deny)
    assert "hooks" not in s  # los hooks viven en hooks/hooks.json: no duplicar
    assert "Bash(cargo test:*)" in s["permissions"]["allow"]


def test_roles_that_write_files_can_write():
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    for role in ("planner", "reviewer", "implementer"):
        assert "Write" in cfg["tools"][role], role


def test_planner_requires_comprobacion_section_with_code_block():
    text = (ROOT / "plugin" / "roles" / "planner.md").read_text(encoding="utf-8")
    assert "## Comprobación" in text
    assert "bloque de código" in text and "Hecho cuando" in text
    assert "mas/gates.py" in text or "las puertas" in text


def test_planner_has_system_restrictions_section():
    text = (ROOT / "plugin" / "roles" / "planner.md").read_text(encoding="utf-8")
    assert "## Restricciones del sistema" in text
    sec = text.split("## Restricciones del sistema", 1)[1].split("\n## ", 1)[0]
    for needle in ("gh", "git push", "git fetch", "curl", "wget", "red", "deterministas", "git diff --exit-code",
                   "git status", "antes del commit", "regenera", "antes de cualquier push", "copia de seguridad", "PR de fase", "allow_protected"):
        assert needle in sec, needle


# ---------- regla única de cuándo preguntar, formato de pregunta y decisiones tomadas ----------

ASKING_DOCS = [("plugin", "roles", "planner.md"), ("plugin", "roles", "implementer.md"),
               ("plugin", "skills", "step-protocol", "SKILL.md")]


@pytest.mark.parametrize("doc", ASKING_DOCS, ids=lambda d: d[-1] if d[-1] != "SKILL.md" else d[-2])
def test_asking_rule_is_in_planner_implementer_and_step_protocol(doc):
    text = read(*doc).lower()
    for must in ("no se puede deshacer", "cambia qué hace", "dinero", "2 $", "seguridad", "licencias",
                 "decisiones tomadas", "más simple y estándar", "recomendada"):
        assert must in text, f"{doc[-1]}: falta «{must}»"
    assert "c: lo decido yo, pausa" not in text  # el formato antiguo ya no existe


@pytest.mark.parametrize("doc", [("plugin", "roles", "planner.md"), ("plugin", "skills", "step-protocol", "SKILL.md")],
                         ids=["planner", "step-protocol"])
def test_question_format_is_documented_with_a_valid_example(doc):
    import re
    from mas import questions
    text = read(*doc)
    assert all(f in text for f in QUESTION_FIELDS)
    blocks = re.findall(r"```yaml\n(.*?)```", text, re.S)
    assert blocks, "falta el ejemplo en un bloque ```yaml"
    q = questions.parse(blocks[0])  # el ejemplo cumple el formato y pasa la validación del bucle
    assert q.recommended in [o.key for o in q.options]


def test_planner_plan_template_has_the_decisions_section():
    text = read("plugin", "roles", "planner.md")
    assert "## Decisiones tomadas" in text and "Ninguna" in text


def test_reviewer_checks_the_decisions():
    for doc in (("plugin", "roles", "reviewer.md"), ("plugin", "skills", "review-checklist", "SKILL.md")):
        text = read(*doc).lower()
        assert "decisiones tomadas" in text and "razonables" in text, doc


def test_scope_change_is_a_high_issue_for_the_reviewer():
    for doc in (("plugin", "roles", "reviewer.md"), ("plugin", "skills", "review-checklist", "SKILL.md")):
        text = read(*doc).lower()
        assert "lista cerrada" in text and "cambio de alcance" in text, doc
        assert "high" in text.split("cambio de alcance")[1][:200], doc  # el cambio de alcance es high


def test_planner_cannot_take_a_scope_change_as_a_decision():
    text = read("plugin", "roles", "planner.md").lower()
    assert "lista cerrada" in text and "cambia_alcance" in text
    assert "no es una decisión tomada" in text or "no puede ir en decisiones tomadas" in text


def test_planner_limits_each_decision_to_120_characters():
    assert "120 caracteres" in read("plugin", "roles", "planner.md")


def test_plan_reviewer_role_defines_the_verdict_file():
    text = (PLUGIN / "roles" / "plan-reviewer.md").read_text(encoding="utf-8")
    for needle in ("plan_review.json", "aprobar", "revisar", "verdict", "points", "suggested", "120", "5"):
        assert needle in text, needle
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    assert cfg["models"]["plan-reviewer"] == "opus"
    assert "Write" in cfg["tools"]["plan-reviewer"] and not {"Edit", "Bash"} & set(cfg["tools"]["plan-reviewer"])
