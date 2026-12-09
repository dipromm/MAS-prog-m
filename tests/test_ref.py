from pathlib import Path

from mas import ref

PLAN_DIR = Path(__file__).resolve().parent.parent / "plan"

DOC = """# Título

Intro.

## Qué copiar: ¿sí o no?

texto a

### Sub

texto sub

## Qué copiar: ¿sí o no?

segundo

```
## no es sección
```

## Árbol / Final

fin
"""


def test_slug():
    assert ref.slug("Qué copiar: ¿sí o no?") == "que-copiar-si-o-no"
    assert ref.slug("???") == "seccion"


def test_split():
    secs = ref.split(DOC)
    assert [n for n, _ in secs] == [
        "intro", "que-copiar-si-o-no", "que-copiar-si-o-no-2", "arbol-final"]
    body = dict(secs)
    assert "### Sub" in body["que-copiar-si-o-no"]
    assert "## no es sección" in body["que-copiar-si-o-no-2"]
    assert body["intro"].startswith("# Título")


def test_split_docs(tmp_path):
    plan = tmp_path / "plan"
    plan.mkdir()
    (plan / "timeline.md").write_text("# t\n", encoding="utf-8")
    (plan / "otro-doc.md").write_text(DOC, encoding="utf-8")
    written = ref.split_docs(plan, plan / "ref")
    final = plan / "ref" / "otro-doc" / "arbol-final.md"
    assert final.read_text(encoding="utf-8").startswith("## Árbol")
    assert not (plan / "ref" / "timeline").exists()
    assert len(written) == 4


def test_split_docs_cleans_stale(tmp_path):
    plan = tmp_path / "plan"
    plan.mkdir()
    (plan / "d.md").write_text("## A\n\nx\n", encoding="utf-8")
    ref.split_docs(plan, plan / "ref")
    (plan / "d.md").write_text("## B\n\nx\n", encoding="utf-8")
    ref.split_docs(plan, plan / "ref")
    assert sorted(p.name for p in (plan / "ref" / "d").iterdir()) == ["b.md"]


def test_real_doc(tmp_path):
    written = ref.split_docs(PLAN_DIR, tmp_path / "ref")
    names = {p.name for p in (tmp_path / "ref" / "plan-maximo-rendimiento").iterdir()}
    assert "arquitectura.md" in names and "hardware.md" in names
    others = [w for w in written if "plan-maximo-rendimiento" not in str(w)]  # otros documentos de plan/ (esquema v2)
    assert len(written) - len(others) == len(names) >= 10 and others
