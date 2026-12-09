from pathlib import Path

import pytest

from mas import timeline as tl

PLAN = Path(__file__).resolve().parent.parent / "plan" / "timeline.md"

SAMPLE = """# Doc

## F0 · Base (hecha)

- [x] F0-1 · Uno
- [x] F0-6b · Seis b

## F1 · Fase uno

Intro de fase.

### F1-1 · Primero `[pipeline]`

**Objetivo.** Hacer A.

**Contexto.** Porque sí.

**Qué hacer.**

- Cosa 1
- Cosa 2

**Ficheros.** `a.py`.

**Hecho cuando.** Pasa `pytest`.

**Depende de.** F0.

- [ ] Terminado

### F1-2 · Segundo

**Objetivo.** Hacer B.

**Contexto.** c

**Qué hacer.**

- x

**Ficheros.** b

**Hecho cuando.** ok

**Depende de.** F1-1, F0-6b.

- [x] Terminado
"""


def make(deps_by_id):
    out = []
    for i, deps in deps_by_id.items():
        out.append(f"### {i} · T{i}\n\n**Objetivo.** o\n\n**Depende de.** {deps}.\n\n- [ ] Terminado\n")
    return "## F0 · B\n\n- [x] F0-1 · u\n\n## F1 · F\n\n" + "\n".join(out)


def test_parse_sample():
    steps = tl.parse(SAMPLE)
    assert [s.id for s in steps] == ["F0-1", "F0-6b", "F1-1", "F1-2"]
    f0 = steps[0]
    assert f0.done and f0.phase == "F0" and f0.title == "Uno"
    s = steps[2]
    assert (s.phase, s.title, s.pipeline, s.done) == ("F1", "Primero", True, False)
    assert s.phase_title == "Fase uno"
    assert s.objetivo == "Hacer A."
    assert s.que_hacer == "- Cosa 1\n- Cosa 2"
    assert s.ficheros == "`a.py`."
    assert s.hecho_cuando == "Pasa `pytest`."
    assert s.depende == ["F0-1", "F0-6b"]  # "F0" se expande a la fase entera
    s2 = steps[3]
    assert not s2.pipeline and s2.done and s2.depende == ["F1-1", "F0-6b"]


def test_unknown_dependency():
    with pytest.raises(tl.TimelineError, match="F9-9"):
        tl.parse(make({"F1-1": "F9-9"}))


def test_cycle_detected():
    with pytest.raises(tl.TimelineError, match="ciclo"):
        tl.parse(make({"F1-1": "F1-3", "F1-2": "F1-1", "F1-3": "F1-2"}))


def test_self_cycle():
    with pytest.raises(tl.TimelineError, match="ciclo"):
        tl.parse(make({"F1-1": "F1-1"}))


def test_duplicate_id():
    with pytest.raises(tl.TimelineError, match="duplicado"):
        tl.parse(make({"F1-1": "F1-1b"}) + "\n" + make({"F1-1": "F1-1b"}))


def test_order_is_topological_and_stable():
    steps = tl.parse(make({"F1-1": "F1-2", "F1-2": "F0", "F1-3": "F0"}))
    assert [s.id for s in tl.order(steps)] == ["F0-1", "F1-2", "F1-1", "F1-3"]


def test_card_contents():
    steps = tl.parse(SAMPLE)
    card = tl.card(steps[2])
    assert card.startswith("# F1-1 · Primero")
    for needle in ("[pipeline]", "Hacer A.", "- Cosa 2", "Depende de: F0"):
        assert needle in card


def test_write_cards(tmp_path):
    steps = tl.parse(SAMPLE)
    tl.write_cards(steps, tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "F0-1.md", "F0-6b.md", "F1-1.md", "F1-2.md"]


def test_next_step():
    steps = tl.parse(SAMPLE)
    f0 = {"F0-1", "F0-6b"}
    assert tl.next_step(steps, done=f0).id == "F1-1"
    assert tl.next_step(steps, done=f0 | {"F1-1"}).id == "F1-2"
    assert tl.next_step(steps, done=f0 | {"F1-1", "F1-2"}) is None


def test_next_waits_for_dependencies():
    steps = tl.parse(make({"F1-1": "F1-2", "F1-2": "F0"}))
    assert tl.next_step(steps, done={"F0-1"}).id == "F1-2"


def test_next_skips_manual():
    steps = tl.parse(make({"F1-1": "F0", "F1-2": "F0"}))
    assert tl.next_step(steps, done={"F0-1"}, skip={"F1-1"}).id == "F1-2"


# --- timeline real ---------------------------------------------------------

@pytest.fixture(scope="module")
def real():
    return tl.parse(PLAN.read_text(encoding="utf-8"))


def test_real_counts(real):
    nuevos = [s for s in real if s.phase != "F0"]
    assert len(nuevos) == 66
    assert [s.id for s in real if s.phase == "F0"] == [
        "F0-1", "F0-2", "F0-3", "F0-4", "F0-5", "F0-6", "F0-6b", "F0-7"]
    assert all(s.done for s in real if s.phase == "F0")
    assert not any(s.done for s in nuevos)


def test_real_fields_complete(real):
    for s in (s for s in real if s.phase != "F0"):
        for f in ("title", "objetivo", "contexto", "que_hacer", "ficheros", "hecho_cuando"):
            assert getattr(s, f), (s.id, f)
        assert s.depende, s.id


def test_real_pipeline_marks(real):
    by = {s.id: s for s in real}
    assert by["F1-2"].pipeline and by["F3-3"].pipeline
    assert not by["F1-1"].pipeline and not by["F3-14"].pipeline
    assert "[pipeline]" not in by["F1-2"].title


def test_real_dependencies(real):
    by = {s.id: s for s in real}
    assert by["F1-2"].depende == ["F1-1"]
    assert by["F3-1"].depende == ["F2-5", "F1-2", "F3-0"]
    assert by["F8-1"].depende == ["F3-16", "F3-15"]
    assert all(d.startswith("F0-") for d in by["F1-1"].depende)


def test_real_f2_0_opens_phase_f2_and_lists_the_f1_leftovers(real):
    f2 = [s for s in real if s.phase == "F2"]
    s = f2[0]
    assert s.id == "F2-0" and s.title == "Ajustes de F1" and s.depende
    for text in ("400.7", "DamageDealt.target", "base + índice", "pr.md"):
        assert text in s.que_hacer
    assert "issues low" in s.hecho_cuando


def test_real_order_complete(real):
    assert len(tl.order(real)) == len(real)


def test_real_next_is_f1_1(real):
    done = {s.id for s in real if s.done}
    assert tl.next_step(real, done, skip={"F1-0"}).id == "F1-1"
    assert tl.next_step(real, done).id == "F1-0"  # sin saltar manuales


def test_real_cards_are_small(real, tmp_path):
    tl.write_cards(real, tmp_path)
    assert len(list(tmp_path.glob("*.md"))) == 66 + 8
    sizes = [len(p.read_text(encoding="utf-8")) // 4 for p in tmp_path.glob("F[1-9]*.md")]
    assert sum(sizes) / len(sizes) < 700
    assert max(sizes) < 1300


def test_real_f3_0_opens_phase_f3_with_the_f2_leftovers(real):
    f3 = [s for s in real if s.phase == "F3"]
    s = f3[0]
    assert s.id == "F3-0" and s.title == "Ajustes de F2" and s.depende == ["F2-5"]
    for text in (".env", "DrawCards", "DrawCard", "unknown_block_fails", "schema_is_deterministic",
                 "Filter.zone", "fecund_greenshell", "out[0]", "pr.md"):
        assert text in s.que_hacer, text  # la sesión no lee runs/: los issues van en la ficha
    assert "test" in s.hecho_cuando and "issues cerrados" in s.hecho_cuando
    assert next(x for x in f3 if x.id == "F3-1").depende == ["F2-5", "F1-2", "F3-0"]  # F3 empieza por los ajustes
