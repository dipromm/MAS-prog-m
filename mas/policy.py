"""Política por paso: clase de cada paso (plan/policy.yaml)."""
from pathlib import Path

import yaml


class PolicyError(ValueError):
    pass


DESCRIPTIONS = {
    "auto": "Lo hace entero y solo avisa al terminar la fase",
    "critical": "Enseña el plan y espera el OK antes de implementar",
    "training": "Prepara y comprueba el entreno; pide OK para lanzarlo y vigila las métricas",
    "manual": "Se salta el paso, manda la ficha y espera a que se marque hecho",
}

# Asignación inicial (docs/plan-mas.md, "Política por paso"). Todo lo demás es auto.
DEFAULT = {
    "auto": [],
    "critical": ["F2-2", "F3-3", "F3-14", "F7-5", "F8-1"],
    "training": ["F4-7", "F5-3", "F5-4", "F5-5", "F5-6", "F5-7", "F6-4", "F9-3"],
    "manual": ["F1-0", "F5-1", "F5-2", "F10-4"],
}


def default_text():
    lines = ["# Clase de cada paso. Lo que no aparezca aquí es `auto`.", "default: auto", "classes:"]
    for cls, ids in DEFAULT.items():
        lines.append(f"  {cls}:")
        lines.append(f"    description: {DESCRIPTIONS[cls]}")
        lines.append(f"    steps: [{', '.join(ids)}]")
    return "\n".join(lines) + "\n"


def write_default(path):
    """Crea la política inicial si no existe (no pisa ediciones). Devuelve si escribió."""
    path = Path(path)
    if path.exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(default_text(), encoding="utf-8", newline="\n")
    return True


def default_map():
    return {i: cls for cls, ids in DEFAULT.items() for i in ids}


def load(path):
    """Devuelve {id: clase} para los pasos con clase explícita."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    out = {}
    for cls, body in (data.get("classes") or {}).items():
        if cls not in DESCRIPTIONS:
            raise PolicyError(f"clase desconocida: {cls}")
        for i in (body or {}).get("steps") or []:
            if i in out:
                raise PolicyError(f"{i} está en dos clases ({out[i]} y {cls})")
            out[i] = cls
    return out


def class_of(mapping, step_id):
    return mapping.get(step_id, "auto")


def check_ids(mapping, known_ids):
    unknown = sorted(set(mapping) - set(known_ids))
    if unknown:
        raise PolicyError("pasos de la política que no existen en el timeline: " + ", ".join(unknown))
