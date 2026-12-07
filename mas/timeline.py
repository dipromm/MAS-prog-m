"""Parser del timeline: plan/timeline.md -> pasos, dependencias y fichas."""
import re
from dataclasses import dataclass, field
from pathlib import Path

ID = r"F\d+-\d+[a-z]?"
PHASE_RE = re.compile(r"^## (F\d+) · (.+?)\s*$")
STEP_RE = re.compile(rf"^### ({ID}) · (.+?)\s*$")
LIST_RE = re.compile(rf"^- \[([ xX])\] ({ID}) · (.+?)\s*$")
FIELD_RE = re.compile(r"^\*\*(.+?)\.\*\*\s*(.*)$")
CHECK_RE = re.compile(r"^- \[([ xX])\] Terminado\s*$")
DEP_RE = re.compile(rf"F\d+(?:-\d+[a-z]?)?")
PIPELINE = "`[pipeline]`"

FIELDS = {
    "Objetivo": "objetivo",
    "Contexto": "contexto",
    "Qué hacer": "que_hacer",
    "Ficheros": "ficheros",
    "Hecho cuando": "hecho_cuando",
    "Depende de": "depende_raw",
}


class TimelineError(ValueError):
    pass


@dataclass
class Step:
    id: str
    phase: str
    title: str
    phase_title: str = ""
    pipeline: bool = False
    objetivo: str = ""
    contexto: str = ""
    que_hacer: str = ""
    ficheros: str = ""
    hecho_cuando: str = ""
    depende_raw: str = ""
    depende: list = field(default_factory=list)
    done: bool = False


def _phase_of(step_id):
    return step_id.split("-")[0]


def parse(text):
    """Devuelve los pasos en el orden del documento, con dependencias resueltas."""
    steps, seen = [], set()
    phase = phase_title = None
    cur = None  # paso en curso (bloque ###)
    fld = None  # campo en curso
    buf = {}

    def add(step):
        if step.id in seen:
            raise TimelineError(f"paso duplicado: {step.id}")
        seen.add(step.id)
        steps.append(step)

    def close():
        nonlocal cur, fld, buf
        if cur is not None:
            for name, lines in buf.items():
                setattr(cur, name, "\n".join(lines).strip())
        cur = fld = None
        buf = {}

    for line in text.splitlines():
        m = PHASE_RE.match(line)
        if m or line.startswith("## "):
            close()
            phase, phase_title = (m.group(1), m.group(2)) if m else (None, "")
            continue
        m = STEP_RE.match(line)
        if m and phase:
            close()
            cur = Step(m.group(1), _phase_of(m.group(1)), m.group(2).replace(PIPELINE, "").strip(),
                       phase_title, pipeline=PIPELINE in m.group(2))
            add(cur)
            continue
        if cur is None:
            m = LIST_RE.match(line)
            if m and phase:
                add(Step(m.group(2), _phase_of(m.group(2)), m.group(3), phase_title,
                         done=m.group(1) in "xX"))
            continue
        m = CHECK_RE.match(line)
        if m:
            cur.done = m.group(1) in "xX"
            fld = None
            continue
        m = FIELD_RE.match(line)
        if m and m.group(1) in FIELDS:
            fld = FIELDS[m.group(1)]
            buf[fld] = [m.group(2)]
            continue
        if fld:
            buf[fld].append(line)
    close()
    _resolve(steps)
    return steps


def _resolve(steps):
    by_id = {s.id: s for s in steps}
    phases = {}
    for s in steps:
        phases.setdefault(s.phase, []).append(s.id)
    for s in steps:
        deps = []
        for tok in DEP_RE.findall(s.depende_raw):
            if "-" in tok:
                if tok not in by_id:
                    raise TimelineError(f"{s.id} depende de un paso que no existe: {tok}")
                found = [tok]
            else:
                if tok not in phases:
                    raise TimelineError(f"{s.id} depende de una fase que no existe: {tok}")
                found = phases[tok]
            deps += [d for d in found if d not in deps]
        s.depende = deps
    _check_cycles(steps, by_id)


def _check_cycles(steps, by_id):
    state = {}  # id -> 1 visitando, 2 hecho

    def visit(i, path):
        if state.get(i) == 2:
            return
        if state.get(i) == 1:
            ciclo = path[path.index(i):] + [i]
            raise TimelineError("ciclo de dependencias: " + " -> ".join(ciclo))
        state[i] = 1
        for d in by_id[i].depende:
            visit(d, path + [i])
        state[i] = 2

    for s in steps:
        visit(s.id, [])


def order(steps):
    """Orden topológico estable: respeta el del documento cuando puede."""
    pending, done, out = list(steps), set(), []
    while pending:
        for s in pending:
            if all(d in done for d in s.depende):
                pending.remove(s)
                done.add(s.id)
                out.append(s)
                break
        else:  # no puede ocurrir: parse() ya descartó los ciclos
            raise TimelineError("ciclo de dependencias")
    return out


def next_step(steps, done, skip=()):
    """Primer paso (en orden del documento) no hecho, no saltado y con dependencias hechas."""
    for s in steps:
        if s.id in done or s.id in skip:
            continue
        if all(d in done for d in s.depende):
            return s
    return None


def card(s):
    """Ficha de un paso: lo único que ve el agente (unos 500 tokens)."""
    head = [f"# {s.id} · {s.title}", "", f"Fase: {s.phase} · {s.phase_title}"]
    if s.pipeline:
        head.append("Marca: [pipeline]")
    if s.phase == "F0":
        return "\n".join(head + ["Estado: hecha", ""])
    head.append(f"Depende de: {s.depende_raw.strip().rstrip('.')}")
    out = head + [
        "",
        f"**Objetivo.** {s.objetivo}",
        "",
        f"**Contexto.** {s.contexto}",
        "",
        "**Qué hacer.**",
        "",
        s.que_hacer,
        "",
        f"**Ficheros.** {s.ficheros}",
        "",
        f"**Hecho cuando.** {s.hecho_cuando}",
        "",
    ]
    return "\n".join(out)


def write_cards(steps, out_dir):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for s in steps:
        (out_dir / f"{s.id}.md").write_text(card(s), encoding="utf-8", newline="\n")


def sync_state(state, steps):
    """Da de alta los pasos en la base y marca como hechos los que el timeline da por hechos."""
    for s in steps:
        state.add(s.id)
        if s.done and state.get(s.id).status != "done":
            state.set_status(s.id, "done")
