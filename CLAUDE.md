# MAS-prog-m

Orquestador multiagente en Python (sin IA propia). Recorre `plan/timeline.md`
paso a paso y lanza sesiones de `claude -p` por rol (planificador, implementador,
revisor, resumidor) sobre el repo `magic`. Hace él mismo git, tests y CI; avisa
por Telegram. Diseño completo: `docs/plan-mas.md` (sección "Estructura").

## Comandos

- `bin/mas-start [args]` — arranca `mas run` en una sesión tmux llamada `mas` con el venv de MAS (si ya existe, no hace nada). `tmux attach -t mas` para verla; registro en `runs/mas-start.log`
- `python -m mas run` — recorre las fases; con `channel: telegram` no termina al acabar el trabajo ni al bloquearse: sigue escuchando (resumen diario y comandos) hasta `/stop` o Ctrl+C
- `python -m mas status` — estado de los pasos (base SQLite en `runs/state.db`)
- `python -m mas telegram-listen` — escucha en Telegram sin ejecutar pasos (con `channel: telegram`): prueba de `/status`
- `python -m mas telegram-setup` — guarda en `.env` el chat ID del último mensaje al bot (token en `.env`, nunca versionado ni en logs)
- `python -m pytest -q` — tests
- `pip install -e .[dev]` — instalar en modo editable
- `python scripts/sandbox_gitops.py --config config.sandbox.yaml` — prueba real de git y CI (fase, paso, push, PR, `gh run watch`; sin merge) contra el repo privado desechable `dipromm/MAS-sandbox`

## Entorno

- Un único venv para MAS: `~/.venvs/mas` (WSL2, `pip install -e '.[dev]'`). `bin/mas-start` lo activa; no hay otro.
- El repo objetivo tiene el suyo (pytest, ruff, torch...): `paths.target_venv` en `config.yaml`. Va el primero en el `PATH` de hooks, puertas y sesiones de claude, y `mas-check` usa su python.

## Estructura

- `mas/cli.py` — CLI (argparse): `status|next|sync|run|step|pause|resume`
- `mas/loop.py` — bucle del paso y de la fase (etapas guardadas en `state.db`, se reanuda tras un corte)
- `mas/lessons.py` — lecciones de fase: al cerrar cada fase el resumidor condensa en `plan/lecciones.md` (hasta 10 líneas) lo que costó intentos o rondas, a partir de `runs/<paso>/log.md` y del historial de `state.db`; el planner las recibe siempre
- Revisor de planes (`plugin/roles/plan-reviewer.md`, opus, solo lectura): en pasos critical y training compara `plan.md` con la ficha y las restricciones del planner y escribe `plan_review.json` (aprobar o revisar, hasta 5 puntos de 120 caracteres y un texto para `/revisar`); si dice revisar, replanifica sola una vez; el canal enseña veredicto y puntos encima del plan
- Red caída o sesión sin respuesta (`runner.timeout_s`, 1 h por sesión; el JSON final de claude impide medir inactividad): se corta y se reintenta la etapa sin contar intento (`runner.transient_retries`, espera `runner.retry_wait_s` creciente); después bloquea y avisa. Al reabrir o reintentar un paso, intentos y rondas se archivan en la tabla `step_history` (los informes suman historial y contador actual)
- `mas/gates.py`, `mas/gitops.py` — puertas (mas-check, Hecho cuando, diff, integridad) y git/PR/CI
- `mas/security.py` — puertas de secretos, ficheros ignorados y dependencias (`gates.security`; requiere gitleaks, cargo-audit y pip-audit). Python: `pip-audit --path` sobre el site-packages de `paths.target_venv` (no re-resuelve pyproject) y compara con `runs/_baseline/pip-audit.json`, que se renueva al abrir cada fase; un fallo interno de pip-audit se reintenta una vez y bloquea como fallo de herramienta, no como vulnerabilidad
- `mas/channel.py` — interfaz `Channel` con el usuario (`console` o `telegram` en `config.yaml`); `bin/` — `mas-test`, `mas-check`
- `mas/telegram.py` — `TelegramChannel`: Bot API con urllib, hilo de sondeo, órdenes en SQLite; `mas/report.py` — textos de /status, /budget, /log, /credit y el resumen diario
- `mas/state.py` — estado por paso en SQLite: estado, intentos, coste, decisiones tomadas y ajustes (crédito de la API)
- `mas/questions.py` — formato YAML de `questions.md` (validación, mensaje y botones de Telegram); regla única de cuándo preguntar en `plugin/` (planner, implementer, step-protocol)
- `config.yaml` — rutas, modelos, presupuestos
- `plan/` — timeline y `policy.yaml` (versionados, `policy.yaml` se edita a mano)
- `plan/steps/` y `plan/ref/` son derivados: se regeneran con `python -m mas sync`
- `runs/` y `ledger.csv` no se versionan
- `tests/` — pytest

## Convenciones

- Python 3.13, dependencias mínimas (hoy solo pyyaml).
- Todo `open`/`read_text`/`write_text` con `encoding="utf-8"` explícito (lo vigila un test).
- Test primero: escribe el test, míralo fallar, implementa.
- NUNCA llamar al `claude` real en los tests: usar `tests/fake_claude.py`. Ni a Telegram real: `tests/fake_telegram.py`.
- Nunca tocar `main` ni hacer merge: lo fusiona el usuario.
- Una rama por hito; commits pequeños con mensaje `tipo: resumen`.
- Estado y rutas nuevas en `config.yaml`, no hardcodeadas.
- Mensajes de usuario en español.
