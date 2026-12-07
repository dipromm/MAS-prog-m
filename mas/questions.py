"""Formato de `questions.md`: YAML fijo que valida el bucle y que Telegram convierte en mensaje y botones.

Campos: titulo (máx. 5 palabras), problema (1 frase sin rutas, nombres de código ni jerga),
por_que_importa (1 frase), motivo_para_preguntar (no_se_deshace | cambia_alcance | coste |
seguridad), recomendada (clave de una opción), opciones (2 a 4, con clave, texto y consecuencia
en 1 frase) y detalles (texto técnico libre, solo se enseña con «Ver detalles»).
"""
import re
from dataclasses import dataclass

import yaml

MOTIVOS = ("no_se_deshace", "cambia_alcance", "coste", "seguridad")
FIELDS = ("titulo", "problema", "por_que_importa", "motivo_para_preguntar", "recomendada",
          "opciones", "detalles")
MAX_TITLE_WORDS = 5
MAX_SENTENCE_WORDS = 40
_KEY_RE = re.compile(r"^[A-Za-z]$")
_PATH_RE = re.compile(r"(?<![\w/])(?!y/o\b|o/y\b)[\w.~-]+[\\/][\w.\\/~-]+")
_FILE_RE = re.compile(r"\b[\w-]+\.(?:py|rs|md|ya?ml|json|toml|txt|csv|sh|js|ts|rdf|lock|cfg|ini|rs)\b", re.I)
_CODE_RES = (
    re.compile(r"`"),
    re.compile(r"\w\(\)"),
    re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b"),            # snake_case
    re.compile(r"\b[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]*)+\b"),         # PascalCase
    re.compile(r"\b[a-z]+(?:[A-Z][a-z0-9]*)+\b"),                 # camelCase
    re.compile(r"\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b"),                 # CONSTANTE
)
_JARGON = {
    "api", "json", "yaml", "esquema", "schema", "test", "tests", "pytest", "commit", "commits", "rama",
    "branch", "merge", "hook", "regex", "refactor", "endpoint", "enum", "parser", "linter", "lint", "cli",
    "sql", "http", "runtime", "dependencia", "dependencias", "módulo", "modulo", "clase", "función",
    "funcion", "variable", "bug", "hash", "cache", "caché", "token", "backend", "frontend", "framework",
    "ruff", "cargo", "git", "script", "pipeline", "stack", "timeout", "checkpoint",
}
_WORD_RE = re.compile(r"[\wáéíóúüñÁÉÍÓÚÜÑ]+")


class QuestionError(ValueError):
    """La pregunta no cumple el formato; `errors` lista todos los fallos (en español)."""

    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = list(errors)


@dataclass(frozen=True)
class Option:
    key: str
    text: str
    consequence: str


@dataclass(frozen=True)
class Question:
    title: str
    problem: str
    why: str
    reason: str
    recommended: str
    options: tuple
    details: str

    def option(self, key):
        return next((o for o in self.options if o.key == str(key).upper()), None)


def _sentences(text):
    return [s for s in re.split(r"(?<=[.!?…])\s+", text.strip()) if s.strip(".!?… ")]


def _plain_problems(text):
    """Rutas, nombres de código y jerga obvia en `text` (lista corta de motivos)."""
    found = []
    if _PATH_RE.search(text) or _FILE_RE.search(text):
        found.append("trae una ruta o un nombre de fichero")
    if any(r.search(text) for r in _CODE_RES):
        found.append("trae nombres de código")
    words = {w.lower() for w in _WORD_RE.findall(text)}
    jargon = sorted(words & _JARGON)
    if jargon:
        found.append(f"usa jerga ({', '.join(jargon)})")
    return found


def _one_sentence(name, text):
    if len(_sentences(text)) != 1:
        return [f"{name} debe ser una sola frase"]
    if len(text.split()) > MAX_SENTENCE_WORDS:
        return [f"{name} es demasiado larga (máx. {MAX_SENTENCE_WORDS} palabras)"]
    return []


def _load(text):
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise QuestionError([f"questions.md no es YAML válido: {str(e).splitlines()[0]}"]) from None
    if not isinstance(data, dict):
        raise QuestionError(["questions.md debe ser un YAML con los campos "
                             + ", ".join(FIELDS) + " (no una pregunta suelta con A:, B:)"])
    return data


def _text(data, field, errors):
    value = data.get(field)
    if not isinstance(value, str) or not value.strip():
        errors.append(f"falta el campo {field} (texto no vacío)")
        return ""
    return value.strip()


def parse(text):
    """Question validada. Lanza QuestionError con todos los fallos de golpe."""
    data = _load(text)
    errors = []
    title = _text(data, "titulo", errors)
    problem = _text(data, "problema", errors)
    why = _text(data, "por_que_importa", errors)
    reason = _text(data, "motivo_para_preguntar", errors)
    recommended = str(data.get("recomendada") or "").strip().upper()
    details = _text(data, "detalles", errors)
    if title:
        if len(title.split()) > MAX_TITLE_WORDS:
            errors.append(f"titulo tiene {len(title.split())} palabras (máx. {MAX_TITLE_WORDS})")
        errors += [f"titulo {p}" for p in _plain_problems(title)]
    if problem:
        errors += _one_sentence("problema", problem)
        errors += [f"problema {p}" for p in _plain_problems(problem)]
    if why:
        errors += _one_sentence("por_que_importa", why)
    if reason and reason not in MOTIVOS:
        errors.append(f"motivo_para_preguntar debe ser uno de: {', '.join(MOTIVOS)}")
    options = _options(data.get("opciones"), errors)
    keys = [o.key for o in options]
    if not recommended:
        errors.append("falta el campo recomendada (la clave de una opción)")
    elif keys and recommended not in keys:
        errors.append(f"recomendada ({recommended}) no es la clave de ninguna opción ({', '.join(keys)})")
    if errors:
        raise QuestionError(errors)
    return Question(title, problem, why, reason, recommended, tuple(options), details)


def _options(raw, errors):
    if not isinstance(raw, list) or not 2 <= len(raw) <= 4:
        errors.append("opciones debe ser una lista de 2 a 4 opciones")
        return []
    out, seen = [], set()
    for i, o in enumerate(raw, 1):
        if not isinstance(o, dict):
            errors.append(f"opciones[{i}] debe tener clave, texto y consecuencia")
            continue
        key = str(o.get("clave") or "").strip().upper()
        text, cons = o.get("texto"), o.get("consecuencia")
        if not _KEY_RE.match(key):
            errors.append(f"opciones[{i}]: la clave debe ser una letra (A, B...)")
        elif key in seen:
            errors.append(f"opciones[{i}]: clave {key} repetida")
        if not isinstance(text, str) or not text.strip():
            errors.append(f"opciones[{i}]: falta el texto")
        if not isinstance(cons, str) or not cons.strip():
            errors.append(f"opciones[{i}]: falta la consecuencia (1 frase)")
        else:
            errors += [f"opciones[{i}]: {e}".replace("consecuencia debe", "la consecuencia debe")
                       for e in _one_sentence("consecuencia", cons)]
        seen.add(key)
        if _KEY_RE.match(key) and isinstance(text, str) and isinstance(cons, str):
            out.append(Option(key, text.strip(), cons.strip()))
    return out


def recommended_option(text):
    """(clave, texto) de la opción recomendada de un questions.md aunque el resto esté mal; None si no
    se puede fiar de ella."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("opciones"), list):
        return None
    rec = str(data.get("recomendada") or "").strip().upper()
    for o in data["opciones"]:
        if isinstance(o, dict) and rec and str(o.get("clave") or "").strip().upper() == rec:
            return rec, str(o.get("texto") or "").strip() or rec
    return None


def recommended_key(text):
    found = recommended_option(text)
    return found[0] if found else None


def build(titulo, problema, por_que_importa, motivo, recomendada, opciones, detalles):
    """Question para las preguntas del propio bucle: `opciones` = [(clave, texto, consecuencia)]."""
    data = {"titulo": titulo, "problema": problema, "por_que_importa": por_que_importa,
            "motivo_para_preguntar": motivo, "recomendada": recomendada,
            "opciones": [{"clave": k, "texto": t, "consecuencia": c} for k, t, c in opciones],
            "detalles": detalles}
    return parse(yaml.safe_dump(data, allow_unicode=True, sort_keys=False))


def ordered(q):
    """Opciones con la recomendada primera."""
    first = [o for o in q.options if o.key == q.recommended]
    return first + [o for o in q.options if o.key != q.recommended]


def render(q, step_id):
    """(texto, [(clave, etiqueta)]) del mensaje de Telegram: solo sale de los campos de la pregunta."""
    opts = ordered(q)
    rec = opts[0]
    lines = [f"{step_id} · {q.title}", q.problem, f"Recomiendo: {rec.text}. {q.why}", ""]
    lines += [f"{o.key}: {o.text}{' (recomendada)' if o is rec else ''} — {o.consequence}" for o in opts]
    buttons = [(o.key, o.text + (" (recomendada)" if o is rec else "")) for o in opts]
    return "\n".join(lines), buttons


def details_text(q, step_id):
    return f"{step_id} · detalles técnicos de «{q.title}»\n{q.details}"
