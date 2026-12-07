"""Parte los documentos de diseño de plan/ por secciones (plan/ref/<doc>/<seccion>.md)."""
import re
import shutil
import unicodedata
from pathlib import Path

EXCLUDE = {"timeline.md"}


def slug(title):
    s = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return s or "seccion"


def split(text):
    """[(nombre, contenido)]: una entrada por `## ` (y `intro` para lo anterior)."""
    chunks, cur, in_code = [("intro", [])], None, False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_code = not in_code
        if not in_code and line.startswith("## "):
            chunks.append((line[3:].strip(), [line]))
        else:
            chunks[-1][1].append(line)
    out, used = [], set()
    for title, lines in chunks:
        body = "\n".join(lines).strip()
        if not body:
            continue
        name = base = "intro" if title == "intro" and not out else slug(title)
        n = 2
        while name in used:
            name, n = f"{base}-{n}", n + 1
        used.add(name)
        out.append((name, body + "\n"))
    return out


def split_docs(plan_dir, out_dir):
    """Parte cada plan/*.md (salvo el timeline). Devuelve las rutas escritas."""
    plan_dir, out_dir = Path(plan_dir), Path(out_dir)
    written = []
    for doc in sorted(plan_dir.glob("*.md")):
        if doc.name in EXCLUDE:
            continue
        target = out_dir / doc.stem
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)
        for name, body in split(doc.read_text(encoding="utf-8")):
            path = target / f"{name}.md"
            path.write_text(body, encoding="utf-8", newline="\n")
            written.append(path)
    return written
