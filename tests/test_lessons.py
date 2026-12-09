"""Lecciones de fase: resumen mecánico, recorte de la respuesta del resumidor y fichero plan/lecciones.md."""
from types import SimpleNamespace

import pytest

from mas import lessons
from mas.state import State


def steps(*ids):
    return [SimpleNamespace(id=i, title=f"Paso {i}") for i in ids]


@pytest.fixture
def st(tmp_path):
    with State(tmp_path / "s.db") as s:
        for i in ("F2-0", "F2-2", "F2-4"):
            s.add(i)
        yield s


def write_log(runs, step, text):
    d = runs / step
    d.mkdir(parents=True)
    (d / "log.md").write_text(text, encoding="utf-8", newline="\n")


def test_digest_counts_lifetime_attempts_and_lists_clean_steps_in_one_line(st, tmp_path):
    for _ in range(3):
        st.add_attempt("F2-4")
    st.add_fix("F2-4")
    st.reset_counters("F2-4", "reabierto")  # lo archivado cuenta
    st.add_attempt("F2-4")
    write_log(tmp_path, "F2-4", "2026-12-09 10:46 intento fallido 1/3 en plan: una línea de Decisiones tiene 121 caracteres\n"
                                "2026-12-09 10:47 etapa implement\n")
    text = lessons.digest(steps("F2-0", "F2-4"), st, tmp_path)
    assert "F2-4 · Paso F2-4: 4 intentos, 1 rondas de revisión" in text
    assert "intento fallido 1/3 en plan" in text and "etapa implement" not in text  # solo lo que costó
    assert "2026-12-09" not in text  # sin fechas
    assert text.rstrip().endswith("Sin problemas: F2-0.")


def test_digest_of_a_clean_phase_has_only_the_clean_line(st, tmp_path):
    assert lessons.digest(steps("F2-0", "F2-2"), st, tmp_path) == "Sin problemas: F2-0, F2-2."


def test_parse_lines_keeps_only_bullets_caps_count_and_length():
    answer = "Aquí van:\n" + "\n".join(f"- lección {i}" for i in range(15)) + "\n- " + "x" * 400 + "\ntexto suelto"
    got = lessons.parse_lines(answer)
    assert len(got) == lessons.MAX_LINES and all(l.startswith("- ") for l in got)
    long = lessons.parse_lines("- " + "x" * 400)[0]
    assert len(long) <= lessons.MAX_CHARS + 2 and long.endswith("…")
    assert lessons.parse_lines("sin viñetas") == []
    assert lessons.parse_lines("* uno\n1. dos\n2) tres") == ["- uno", "- dos", "- tres"]


def test_fallback_lines_one_per_troubled_step_or_a_clean_note(st, tmp_path):
    st.add_attempt("F2-2")
    st.add_fix("F2-2")
    write_log(tmp_path, "F2-2", "2026-12-09 08:59 bloqueado: pip-audit falló\n")
    got = lessons.fallback_lines(steps("F2-0", "F2-2"), st, tmp_path)
    assert len(got) == 1 and got[0].startswith("- F2-2 costó 1 intentos y 1 rondas") and "pip-audit" in got[0]
    assert "Sin incidencias" in lessons.fallback_lines(steps("F2-0"), st, tmp_path)[0]


def test_write_creates_file_with_header_and_replaces_a_phase_section(tmp_path):
    f = tmp_path / "plan" / "lecciones.md"
    lessons.write(f, "F1", ["- uno", "- dos"], "2026-12-08")
    lessons.write(f, "F2", ["- tres"], "2026-12-09")
    text = lessons.write(f, "F1", ["- nuevo"], "2026-12-10")  # se reemplaza, no se duplica
    assert text.startswith("# Lecciones de fases anteriores")
    assert text.count("## F1") == 1 and "- nuevo" in text and "- uno" not in text and "- tres" in text
    assert lessons.has_phase(text, "F2") and not lessons.has_phase(text, "F3")
    assert not lessons.has_phase(text, "F")  # F no es prefijo de F1
    assert lessons.read(f) == text.strip()
    assert lessons.read(tmp_path / "no.md") == ""


def test_write_caps_the_lines_per_phase(tmp_path):
    f = tmp_path / "l.md"
    text = lessons.write(f, "F1", [f"- {i}" for i in range(30)], "2026-12-08")
    assert text.count("\n- ") == lessons.MAX_LINES


def test_prompt_asks_for_ten_bullets_and_carries_the_digest():
    p = lessons.prompt("F2", "F2-4 · x: 3 intentos")
    assert "F2" in p and "10 líneas" in p and "F2-4 · x: 3 intentos" in p


def test_committed_lessons_cover_f1_and_f2_within_the_limits():
    from pathlib import Path
    text = (Path(__file__).resolve().parent.parent / "plan" / "lecciones.md").read_text(encoding="utf-8")
    assert lessons.has_phase(text, "F1") and lessons.has_phase(text, "F2")
    for section in text.split("\n## ")[1:]:
        bullets = [l for l in section.splitlines() if l.startswith("- ")]
        assert 1 <= len(bullets) <= lessons.MAX_LINES
        assert all(len(l) <= lessons.MAX_CHARS + 2 for l in bullets), section[:20]
