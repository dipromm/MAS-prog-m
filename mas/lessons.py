"""Lecciones de cada fase: qué costó intentos, rondas de revisión o reaperturas, para que el planner
no repita lo mismo. Se escriben en `plan/lecciones.md` (ruta `paths.lessons`) al cerrar la fase.

El resumidor (haiku) condensa un resumen mecánico de `runs/<paso>/log.md` y de la base de estado; si no
responde, se usa el propio resumen recortado. Aquí no hay IA: solo texto, para poder probarlo."""
import re
from pathlib import Path

MAX_LINES = 10   # líneas por fase
MAX_CHARS = 200  # largo máximo de cada lección
HEADER = ("# Lecciones de fases anteriores\n\n"
          "Lo que costó intentos o rondas en cada fase. El planner lo lee siempre: evita repetirlo.\n")
# Líneas de log.md que cuentan lo que costó trabajo (el resto de etapas es ruido)
_TROUBLE_RE = re.compile(r"intento fallido|revisor: cambios|bloqueado|reabierto|pregunta con formato inv|"
                         r"ronda extra|aprobado automáticamente|sin línea base|aviso de dependencias")
_STAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2} ")
_BULLET_RE = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+(.*\S)\s*$")


def _clip(text, n):
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


def trouble_lines(log_text, limit=6, width=240):
    """Líneas de un log.md que cuentan fallos, rondas o reaperturas, sin la fecha."""
    out = [_clip(_STAMP_RE.sub("", l), width) for l in log_text.splitlines() if _TROUBLE_RE.search(l)]
    return out[:limit]


def digest(steps, state, runs_dir):
    """Resumen mecánico de los pasos de una fase: contadores de toda su vida (con lo archivado al reabrir),
    coste y lo que cuenta su log. Los pasos sin problemas van en una sola línea."""
    parts, clean = [], []
    for s in steps:
        attempts, fixes, ci = state.totals(s.id)
        log = Path(runs_dir) / s.id / "log.md"
        lines = trouble_lines(log.read_text(encoding="utf-8") if log.is_file() else "")
        if not (attempts or fixes or ci or lines):
            clean.append(s.id)
            continue
        cost = state.get(s.id).cost
        parts.append(f"{s.id} · {s.title}: {attempts} intentos, {fixes} rondas de revisión, {ci} fallos de CI, "
                     f"${cost:.2f}")
        parts.extend(f"  - {l}" for l in lines)
    if clean:
        parts.append("Sin problemas: " + ", ".join(clean) + ".")
    return "\n".join(parts)


def parse_lines(text, max_lines=MAX_LINES, max_chars=MAX_CHARS):
    """Las viñetas de la respuesta del resumidor (hasta `max_lines`, recortadas); lo demás se descarta."""
    out = []
    for line in str(text).splitlines():
        m = _BULLET_RE.match(line)
        if m:
            out.append("- " + _clip(m.group(1), max_chars))
    return out[:max_lines]


def fallback_lines(steps, state, runs_dir):
    """Sin resumidor: una línea por paso con problemas, con lo que costó."""
    out = []
    for s in steps:
        attempts, fixes, ci = state.totals(s.id)
        log = Path(runs_dir) / s.id / "log.md"
        lines = trouble_lines(log.read_text(encoding="utf-8") if log.is_file() else "", limit=1, width=120)
        if not (attempts or fixes or ci or lines):
            continue
        why = f" Último aviso: {lines[-1]}" if lines else ""
        out.append(_clip(f"- {s.id} costó {attempts} intentos y {fixes} rondas de revisión.{why}", MAX_CHARS))
    return out[:MAX_LINES] or ["- Sin incidencias: ningún paso necesitó reintentos ni rondas de corrección."]


def prompt(phase, digest_text):
    """Tarjeta para el resumidor."""
    return (f"## Lecciones de la fase {phase}\n"
            f"Escribe como máximo {MAX_LINES} líneas, cada una `- <lección>` de {MAX_CHARS} caracteres como "
            "máximo: lo que costó intentos, rondas de revisión o reaperturas y cómo evitarlo en los pasos "
            "siguientes. Solo hechos del resumen; sin título ni texto fuera de las viñetas.\n\n"
            f"Resumen de la fase {phase}:\n{digest_text}\n")


def has_phase(text, phase):
    return re.search(rf"^## {re.escape(phase)}\b", text, re.M) is not None


def render(phase, lines, date):
    return f"## {phase} ({date})\n" + "\n".join(lines[:MAX_LINES]) + "\n"


def write(path, phase, lines, date):
    """Pone la sección de `phase` en el fichero (la reemplaza si ya estaba). Devuelve el texto final."""
    path = Path(path)
    text = path.read_text(encoding="utf-8") if path.is_file() else HEADER
    if has_phase(text, phase):
        text = re.sub(rf"^## {re.escape(phase)}\b.*?(?=^## |\Z)", "", text, flags=re.M | re.S)
    text = text.rstrip() + "\n\n" + render(phase, lines, date)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return text


def read(path):
    path = Path(path)
    return path.read_text(encoding="utf-8").strip() if path.is_file() else ""


def body(path):
    """Las secciones por fase, sin el encabezado del fichero (lo que se pasa al planner)."""
    text = read(path)
    return text[text.index("## "):] if "## " in text else ""
