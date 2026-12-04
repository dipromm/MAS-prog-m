# MAS-prog-m

Orquestador multiagente en Python (sin IA propia). Recorre `plan/timeline.md`
paso a paso y lanza sesiones de `claude -p` por rol (planificador, implementador,
revisor, resumidor) sobre el repo `magic`. Hace él mismo git, tests y CI; avisa
por Telegram. Diseño completo: `docs/plan-mas.md` (sección "Estructura").

## Comandos

- `python -m mas status` — estado de los pasos (base SQLite en `runs/state.db`)
- `python -m pytest -q` — tests
- `pip install -e .[dev]` — instalar en modo editable

## Estructura

- `mas/cli.py` — CLI (argparse): `status|next|sync|run|step|pause|resume`
- `mas/loop.py` — bucle del paso y de la fase (etapas guardadas en `state.db`, se reanuda tras un corte)
- `mas/gates.py`, `mas/gitops.py` — puertas (mas-check, Hecho cuando, diff, integridad) y git/PR/CI
- `mas/channel.py` — interfaz con el usuario (Telegram en M7); `bin/` — `mas-test`, `mas-check`
- `mas/state.py` — estado por paso en SQLite: estado, intentos, coste
- `config.yaml` — rutas, modelos, presupuestos
- `plan/` — timeline y `policy.yaml` (versionados, `policy.yaml` se edita a mano)
- `plan/steps/` y `plan/ref/` son derivados: se regeneran con `python -m mas sync`
- `runs/` y `ledger.csv` no se versionan
- `tests/` — pytest

## Convenciones

- Python 3.13, dependencias mínimas (hoy solo pyyaml).
- Todo `open`/`read_text`/`write_text` con `encoding="utf-8"` explícito (lo vigila un test).
- Test primero: escribe el test, míralo fallar, implementa.
- NUNCA llamar al `claude` real en los tests: usar `tests/fake_claude.py`.
- Nunca tocar `main` ni hacer merge: lo fusiona el usuario.
- Una rama por hito; commits pequeños con mensaje `tipo: resumen`.
- Estado y rutas nuevas en `config.yaml`, no hardcodeadas.
- Mensajes de usuario en español.
