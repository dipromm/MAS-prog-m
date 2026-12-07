"""questions.md: YAML fijo, validación (campos, jerga, recomendada) y mensaje de Telegram."""
import pytest
import yaml

from mas import questions
from mas.questions import QuestionError, parse, recommended_key, render

GOOD = {
    "titulo": "Alcance de los eventos",
    "problema": "La ficha no dice si hay que incluir los eventos de maná.",
    "por_que_importa": "Incluirlos amplía el trabajo; dejarlos fuera puede obligar a repetirlo luego.",
    "motivo_para_preguntar": "cambia_alcance",
    "recomendada": "A",
    "opciones": [
        {"clave": "A", "texto": "Dejarlos fuera", "consecuencia": "El paso queda como pide la ficha."},
        {"clave": "B", "texto": "Incluirlos", "consecuencia": "Se amplía el alcance del paso."},
    ],
    "detalles": "reglas/adaptador.py:1669 resta maná del pool; ManaAdded no está en events.yaml.",
}


def text(**over):
    data = {**GOOD, **over}
    return yaml.safe_dump({k: v for k, v in data.items() if v is not None}, allow_unicode=True, sort_keys=False)


def errors_of(**over):
    with pytest.raises(QuestionError) as e:
        parse(text(**over))
    return e.value.errors


def test_valid_question_parses_into_its_fields():
    q = parse(text())
    assert q.title == "Alcance de los eventos" and q.reason == "cambia_alcance" and q.recommended == "A"
    assert [(o.key, o.text) for o in q.options] == [("A", "Dejarlos fuera"), ("B", "Incluirlos")]
    assert "ManaAdded" in q.details


@pytest.mark.parametrize("field", ["titulo", "problema", "por_que_importa", "motivo_para_preguntar",
                                   "recomendada", "opciones", "detalles"])
def test_every_field_is_required(field):
    errs = errors_of(**{field: None})
    assert any(field in e for e in errs)


def test_title_has_at_most_five_words():
    assert any("titulo" in e for e in errors_of(titulo="uno dos tres cuatro cinco seis"))
    parse(text(titulo="uno dos tres cuatro cinco"))


def test_problem_must_be_one_sentence():
    errs = errors_of(problema="Primera frase. Segunda frase.")
    assert any("problema" in e and "frase" in e for e in errs)


@pytest.mark.parametrize("bad", [
    "No sé si editar spec/events.yaml o dejarlo.",        # ruta
    "Falta el fichero events.yaml en el proyecto.",       # nombre de fichero
    "El campo `card_type` no existe todavía.",            # backticks
    "Hay que llamar a resolver_tope antes de seguir.",    # snake_case
    "ZoneChange no cubre este caso.",                     # CamelCase
    "El esquema JSON no valida este caso.",               # jerga
    "Falla el pytest del paso.",                          # jerga
    "Hay que hacer commit de esto.",                      # jerga
])
def test_title_and_problem_reject_paths_code_names_and_jargon(bad):
    assert any("problema" in e for e in errors_of(problema=bad))


def test_title_is_checked_for_jargon_too():
    assert any("titulo" in e for e in errors_of(titulo="Cambiar events.yaml"))
    assert any("titulo" in e for e in errors_of(titulo="Revisar el esquema"))


@pytest.mark.parametrize("ok", [
    "El equipo no sabe si dejar el trabajo a medias.",
    "No está claro si se gasta más dinero del previsto.",
    "La ficha admite dos formas de hacerlo y cambian el resultado.",
    "Hace falta decidir si se borra lo anterior y/o se conserva.",
])
def test_plain_language_passes(ok):
    parse(text(problema=ok))


def test_details_may_be_technical():
    parse(text(detalles="`mas/loop.py`, `_stage_review`, esquema JSON, pytest -m fast"))


def test_reason_must_be_one_of_the_four():
    assert any("motivo_para_preguntar" in e for e in errors_of(motivo_para_preguntar="porque sí"))
    for m in ("no_se_deshace", "cambia_alcance", "coste", "seguridad"):
        parse(text(motivo_para_preguntar=m))


def test_recommended_must_be_an_option_key():
    assert any("recomendada" in e for e in errors_of(recomendada="Z"))
    assert any("recomendada" in e for e in errors_of(recomendada=""))


@pytest.mark.parametrize("n", [0, 1, 5])
def test_between_two_and_four_options(n):
    opts = [{"clave": k, "texto": f"op {k}", "consecuencia": "Algo pasa."} for k in "ABCDE"[:n]]
    assert any("opciones" in e for e in errors_of(opciones=opts, recomendada="A"))


def test_each_option_needs_key_text_and_consequence_in_one_sentence():
    base = [{"clave": "A", "texto": "Uno", "consecuencia": "Pasa esto."}]
    bad = {"clave": "B", "texto": "Dos"}
    assert any("consecuencia" in e for e in errors_of(opciones=base + [bad]))
    bad = {"clave": "B", "texto": "Dos", "consecuencia": "Una frase. Y otra."}
    assert any("consecuencia" in e for e in errors_of(opciones=base + [bad]))
    dup = {"clave": "A", "texto": "Dos", "consecuencia": "Pasa lo otro."}
    assert any("repetid" in e for e in errors_of(opciones=base + [dup]))


def test_invalid_yaml_and_non_mapping_are_reported_not_raised_as_yaml_errors():
    for bad in ("¿Qué hago?\nA: uno\nB: dos\n", "- a\n- b\n", "titulo: [sin cerrar", ""):
        with pytest.raises(QuestionError) as e:
            parse(bad)
        assert e.value.errors


def test_all_errors_are_collected_at_once():
    errs = errors_of(titulo=None, motivo_para_preguntar="x", recomendada="Z")
    assert len(errs) >= 3


def test_recommended_key_is_recovered_even_if_the_question_is_otherwise_invalid():
    broken = text(titulo=None, problema="Falla events.yaml")
    assert recommended_key(broken) == "A"
    assert recommended_key(text(recomendada="Z")) is None
    assert recommended_key("no es yaml: [") is None
    assert recommended_key(text(recomendada=None)) is None


def test_render_puts_the_recommended_option_first_and_builds_buttons_from_the_fields():
    q = parse(text(recomendada="B"))
    msg, buttons = render(q, "F1-2")
    lines = msg.splitlines()
    assert lines[0] == "F1-2 · Alcance de los eventos"
    assert lines[1] == GOOD["problema"]
    assert lines[2].startswith("Recomiendo: Incluirlos") and GOOD["por_que_importa"] in lines[2]
    assert [b[0] for b in buttons] == ["B", "A"]
    assert buttons[0][1] == "Incluirlos (recomendada)" and buttons[1][1] == "Dejarlos fuera"
    assert "Se amplía el alcance del paso." in msg and "ManaAdded" not in msg  # los detalles van aparte


def test_render_is_short_title_problem_recommendation_options():
    msg, _ = render(parse(text()), "F1-2")
    assert len([l for l in msg.splitlines() if l.strip()]) <= 3 + 4


def test_details_text_is_the_full_technical_text():
    assert questions.details_text(parse(text()), "F1-2").startswith("F1-2 · detalles técnicos")
    assert "ManaAdded" in questions.details_text(parse(text()), "F1-2")


def test_build_makes_a_valid_question_for_the_loop():
    q = questions.build(titulo="Revisión sin acuerdo", problema="El revisor sigue encontrando fallos.",
                        por_que_importa="Seguir cuesta dinero y tiempo.", motivo="coste", recomendada="A",
                        opciones=[("A", "Otra ronda", "Cuesta unos minutos más."),
                                  ("B", "Aprobar así", "Quedan los fallos señalados.")],
                        detalles="- [medium] x")
    assert q.recommended == "A" and len(q.options) == 2
    with pytest.raises(QuestionError):
        questions.build(titulo="Revisar events.yaml ya mismo por favor", problema="x.", por_que_importa="y.",
                        motivo="coste", recomendada="A",
                        opciones=[("A", "a", "Pasa."), ("B", "b", "Pasa.")], detalles="d")
