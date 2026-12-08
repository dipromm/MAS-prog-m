# Notas para hitos

## M6

- Los pasos "manual" no se saltan en silencio: el piloto manda la ficha por Telegram y espera a que el usuario la marque hecha. Los pasos que dependen de uno manual no pueden quedar bloqueados sin aviso.
- La ficha que ve el planificador debe incluir la ruta absoluta de `runs/<paso>/`, porque `protect.py` bloquea las rutas relativas.
- `Runner.run` devuelve `Result` con `ok=False` (sin excepción) si el modelo se queda sin turnos; el bucle debe tratarlo como un intento fallido.
- El runner tiene un callback `on_wait` para avisar por Telegram cuando espera por el límite de uso.
- Tras un rol de solo lectura se comprueba la integridad del repo (M5).

## M8

- El formato del aviso de límite de uso no está probado contra el `claude` real: confirmarlo en el ensayo M8.
- Para el ensayo: clon de `magic` en el sistema de ficheros de WSL2 (`~/magic`) por velocidad de cargo.
- Telegram: en el primer arranque (sin offset guardado) se descarta lo que hubiera pendiente en getUpdates, para no ejecutar órdenes viejas. Si algo no llega, es lo primero que hay que mirar.
- Telegram: el bot no está probado contra la API real; la prueba manual de M7 es `python -m mas telegram-setup`, poner `channel: telegram`, `python -m mas telegram-listen` y `/status` desde el móvil. Con `channel: telegram`, `mas run` queda esperando órdenes (/resume, /retry, /skip) cuando se bloquea.
- `/skip F3-6` pide confirmación con botones (lista lo que depende del paso) y lo marca `skipped`, no `done`: lo que depende de él empieza igualmente y el PR de la fase lo lista como saltado. `/retry` reencola los bloqueados; `/resume` solo quita la pausa.
- Un solo proceso sondea Telegram (lock en la tabla `tg_lock` de `state.db`, con latido). Un segundo proceso avisa y no sondea; si el titular murió en el mismo equipo, se toma el relevo al instante. Entre WSL2 y Windows (otro `sys.platform`) solo caduca por falta de latido (`telegram.lock_lease_s`, 120 s).


## M7b

- Comprobado en WSL2 el 2026-12-07: sin `ANTHROPIC_API_KEY` global (ni en Windows ni en WSL2), el runner lee `MAS_ANTHROPIC_API_KEY` de `.env`, una sesión real de haiku sale por la API (coste $0.0017) y el ledger anota `paid_with=api`.
- El error real de saldo insuficiente NO se ha visto todavía: los patrones de `credit.exhausted_patterns` son los previstos, no un texto real. Cuando salte, guardar aquí el texto exacto y ajustar `config.yaml`. Lo mismo para el aviso real de límite de uso.


## M8 · Ensayo en seco de F1-2 (2026-12-07)

Resultado: F1-2 `done` en `~/magic-ensayo` (rama `step/F1-2`), revisor aprobó. Coste $2.76 en 15 sesiones, todas `ok` y `paid_with=api`. No apareció ningún error real de saldo ni de límite de uso: los patrones de `config.yaml` siguen sin confirmar contra texto real.

Desviaciones respecto al encargo: `mas run --step` no existe, se usó `python -m mas step F1-2`; el ensayo usa `runs-ensayo/`, `ledger-ensayo.csv` y su propia `state.db` (no mezcla con los reales) y un remoto local vacío (`~/magic-ensayo-remote.git`) para no empujar `step/*` ni `phase/*` a GitHub; F1-1 se marcó `skipped` en la base del ensayo para cumplir la dependencia.

Lo que falló (y cómo quedó):

- **El hook `protect.py` tenía `runs/` fijo**: con `paths.runs: runs-ensayo` bloqueaba al planificador (16 turnos y $0.39 sin plan.md). Arreglado: el runner pasa `MAS_RUNS` y el hook lo lee (test en `test_hooks.py` y `test_runner.py`).
- **El venv de magic debe estar activado al lanzar el piloto**: el hook `stop_gate`/`mas-check` y los comandos de "Hecho cuando" usan el `PATH`. Sin `.venv/bin` en el `PATH` el implementador terminó el paso (85 tests) pero la puerta falló y pidió ayuda por `questions.md`. Las puertas de `gates.py` usaban `sys.executable`, y el venv de MAS no tiene numpy ni torch, así que `mas-check` fallaba. Resuelto después con `paths.target_venv` (ver «Últimos ajustes»): MAS corre en `~/.venvs/mas` y las puertas usan el venv del repo objetivo.
- **WSL mata los procesos en segundo plano al cerrarse la llamada `wsl -e`**: lanzar con `nohup ... &` no sirve; hay que mantener `wsl` vivo. Desde Git Bash hace falta `MSYS_NO_PATHCONV=1` para que no cambie las rutas `/mnt/c/...`. Un `pgrep -f` dentro de `bash -lc` se encuentra a sí mismo: no sirve de comprobación.
- **Telegram**: un `URLError` en `getUpdates` (reintento 1/3, se recuperó solo).
- **El revisor rechazó 3 rondas seguidas** (todas `medium`, sobre `spec/events.yaml`: abreviatura `Dies` y `card_type`, campos de `SpellCast`). Tras `max_fixes: 2` el piloto preguntó por Telegram; tras tu respuesta siguió y aprobó. El texto exacto de la pregunta no se guardó en ningún fichero: conviene que el piloto lo anote en `runs/<paso>/log.md`.
- **Preguntas de Telegram perdidas al matar el proceso**: hubo dos preguntas (`qid` 1 y 2). La 1 (17:32, `questions.md` del implementador sobre el `PATH` del hook) quedó sin atender porque se mató el proceso mientras esperaba; sus dos pulsaciones (`q1:B`) llegaron después, ya sin nadie esperando, y se descartaron como respuestas sueltas. La 2 (17:45, "el revisor rechaza por 3.ª vez") sí llegó: `q2:A` = otra ronda de correcciones. Mejora pendiente: avisar por Telegram de que una respuesta llegó tarde ("esa pregunta ya no está activa", como ya hace `/skip`) y guardar el texto de cada pregunta en `runs/<paso>/log.md`.
- **Commits repetidos**: `step/F1-2` tiene 5 commits (`feat`, `fix`, `fix`, `feat`, `fix`); tras reanudar por la pregunta se repitió el `feat: F1-2 ...`. Cosmético, revisar el squash de la fase.
- **Alcance**: el implementador tocó `.gitignore` de magic (`!spec/*.json`) y `README.md`; añadió 8 eventos fuera de los 19 de la ficha (el revisor lo marcó como `low`). Confirmar con el usuario.

Para ajustar: `step_usd: 3.0` dio justo ($2.76; $0.39 fueron del fallo del hook, descontándolos quedan $2.37). Turnos por sesión: planner 15-16, implementer 6-15, reviewer 7-10, con `max_turns: 40` sobra. El revisor costó más que el implementador ($1.11 en 5 sesiones).


## M8 · Segundo ensayo de F1-2, con preguntas mínimas (2026-12-07)

Resultado: F1-2 `done` en una sola pasada, **0 preguntas** al usuario (ni `qid` ni pulsaciones en la base de Telegram). 7 sesiones y $1.80, todas `ok` y `paid_with=api` (la primera ronda fueron 15 sesiones y $2.76). El revisor pidió 2 rondas (una `high`: el JSON ignorado por `.gitignore`; una `medium`: eventos de maná) y aprobó a la tercera revisión con 4 observaciones `low`, anotadas en `runs-ensayo/F1-2/log.md`. 9 decisiones del planificador guardadas en SQLite. Los resultados de la primera ronda quedan en `runs-ensayo-v1/` y `ledger-ensayo-v1.csv`.

Sin probar en real (solo con fakes): botones «Ver detalles» y «Pausar», la respuesta por defecto a los 30 min, las rondas extra automáticas, `/revisar` y el resumen diario de las 21:00. Con 0 preguntas no hubo ocasión; se verán en el primer paso que pregunte de verdad.

Observaciones:

- El planificador tomó sin preguntar la decisión «añadir eventos extra (maná, efectos continuos, anexos, barajar, mulligan…)», que amplía el vocabulario cerrado de la ficha: roza la condición «cambia QUÉ hace el proyecto». El revisor no la marcó esta vez. Si no te gusta, `/revisar F1-2 <comentario>`. Conviene reforzar en `review-checklist` que ampliar la lista cerrada de la ficha cuenta como cambio de alcance.
- Las decisiones salen largas (hasta ~230 caracteres): el resumen diario las corta a 200. Pedir al planificador líneas más cortas.
- Los comandos de Telegram y el resumen diario solo corren mientras hay un proceso sondeando (`run`, `step` o `telegram-listen`).


## M8 · Últimos ajustes antes del repo real (2026-12-07)

- **Alcance**: añadir elementos a una lista cerrada de la ficha, o hacer algo que la ficha no pide, es cambio de alcance: `high` para el revisor y el planificador no puede tomarlo como decisión (debe preguntar, motivo `cambia_alcance`). Las líneas de `## Decisiones tomadas` no pasan de 120 caracteres: el bucle rechaza el plan si alguna pasa.
- **`mas run` no termina** con Telegram: tras acabar todo, bloquearse o pausarse sigue escuchando (resumen diario y comandos) hasta `/stop` (termina la etapa en curso y sale) o Ctrl+C. `bin/mas-start` lo lanza en tmux (`mas`).
- **Un solo venv de MAS** (`~/.venvs/mas`); `~/mas-venv` borrado. El venv del repo objetivo se declara en `paths.target_venv` (vacío en `config.yaml` hasta decidir dónde vive el venv Linux de `magic`; en el ensayo, `~/magic-ensayo/.venv`).
- **Prueba real de GitHub** (repo privado `dipromm/MAS-sandbox`, `scripts/sandbox_gitops.py`): phase/F0 y step/F0-1, push, CI del paso OK, PR de la fase a `main` abierto (#1, sin merge) y su CI OK. Fallos por el camino: (1) el `gh` de WSL2 no tiene el permiso `workflow`, así que el commit inicial con el workflow se hizo desde Windows; si el piloto llega a tocar `.github/workflows/` desde WSL2 hará falta `gh auth refresh -h github.com -s workflow`; (2) mi primer workflow tenía un `echo "...: ok"` que rompe el YAML y la CI falló en 0 s («workflow file issue»): conviene que `gh run watch` distinga ese caso de un fallo de tests. El nombre de paso de la prueba es `F0-1` porque `gitops` solo admite `step/F<n>-<n>`.


## Preparación del repo real (2026-12-07)

- **`allow_protected`** (`plan/policy.yaml`, mapa paso -> rutas): un paso con excepciones pasa a `critical` (plan + OK) y solo puede tocar esas rutas protegidas, no otras. Lo aplican el hook `protect.py` (variable `MAS_ALLOW_PROTECTED` de la sesión del implementador) y la puerta del diff. Cada ruta debe estar dentro de `plugin/protected.json`; un paso manual no puede tener excepciones. Aplicado: F2-3 -> `.github/workflows/`, F7-5 -> `IA_OWL/`, `IA_JSON/`.
- **Pasos con excepciones por añadir** (sin aplicar, a decidir): F3-11 (auto) escribe `.github/workflows/nightly.yml` según su campo Ficheros y quedaría bloqueado; F3-14 (critical) borra `mazos/bloomburrow_jsonld/` (en «Qué hacer», no en Ficheros); F7-1 guarda un hash en `data/MANIFEST.json`. F10-4 (manual) toca `.github/workflows/pages.yml`, pero lo hace el usuario.
- **CI con error del propio workflow**: `gitops.wait_ci` mira, si la ejecución falla, si terminó sin ningún trabajo (`gh run view --json jobs`): es un error del workflow, no de tests. El bucle bloquea el paso al momento, avisa por Telegram y no reintenta ni resume (`/retry` cuando se arregle). Comprobado contra los dos runs reales de `MAS-sandbox`.
- **Repo real**: `~/magic/.venv` creado con `pip install -e ".[dev]"`; `pytest -m fast` pasa en `~/magic` (78 tests) y `mas-check` también. `config.yaml` apunta a `~/magic`, `~/magic/.venv` y `ci.enabled: true`.
- **CI de `~/magic`**: `on: push:` sin filtros de ramas y `pull_request`, así que se lanza en `phase/*` y `step/*`. Ojo: `concurrency: cancel-in-progress` por rama cancela la ejecución anterior si se empuja dos veces seguidas a la misma rama (el piloto empuja el paso tras cada commit): una ejecución cancelada puede verse como fallo de CI. Instala torch CPU en cada ejecución (puede tardar varios minutos) con `timeout-minutes: 20`.
- **`gh` en WSL2** no tiene el permiso `workflow`: hace falta para F2-3, F3-11 y F10-4 (`gh auth refresh -h github.com -s workflow`).


## M10 · Seguridad

- **Error real de saldo agotado** (F1-3, 2026-12-07 20:52, sesión `f484d631`): texto `Credit balance is too low`, `error: billing_error`, HTTP 400, `isApiErrorMessage: true` (leído del transcript de claude en WSL2). Coincide con el primer patrón de `credit.exhausted_patterns`: no se cambia `config.yaml`. El cambio a la suscripción funcionó (ledger: `credit_exhausted` y la siguiente sesión `ok`). El aviso real de límite de uso sigue sin verse.
- **Puertas** (`mas/security.py`, `gates.security`): secretos antes de cada commit (bloquea, sin mostrar el secreto), ignorados nuevos respecto a antes de la primera implementación, y dependencias comparadas con `origin/main`. Si falta o falla una herramienta activada, el paso se bloquea.


## M10b

- La puerta de dependencias solo corre si el paso cambia `Cargo.toml`, `Cargo.lock`, `pyproject.toml` o `requirements*.txt` respecto a su rama de fase. Los avisos de vulnerabilidades ya presentes en main solo salen en esos pasos.
- `allow_protected`: añadido F2-2 -> `.github/workflows/` (su plan edita `ci.yml`).
- `runs/<paso>/pr.md`, si existe, se copia al cuerpo del PR de la fase.
- F2-0 «Ajustes de F1» añadido (critical). La ficha lleva los issues `low` escritos porque las sesiones trabajan en `magic` y no leen `runs/` de MAS.


## CI por paso y commit exacto (2026-12-07)

- **`ci.per_step`** (por defecto `false`): con `false` el piloto publica cada paso (copia de seguridad) pero solo espera la CI en el PR de fase; con `true`, la espera también en cada paso. `ci.enabled: false` sigue desactivando toda espera (y no publica los pasos).
- **`wait_ci` sigue el commit exacto** (`gh run list --branch B --commit SHA`), no la última ejecución de la rama. Una ejecución cancelada (por `concurrency: cancel-in-progress`) no es un fallo: si llegó un commit más nuevo sigue ese; si no hay otra termina como `missing`. Comprobado contra `MAS-sandbox` (cada rama devuelve la ejecución de su commit).
- **`allow_protected`** ampliado: F3-11 -> `.github/workflows/`, F3-14 -> `mazos/bloomburrow_jsonld/`, F7-1 -> `data/MANIFEST.json`.
- Con `per_step: false` un fallo de tests solo se descubre al final de la fase y bloquea el PR; no hay reintento automático por paso (hay que `/retry` tras arreglarlo). Si en F1 se ve que cuesta más de lo que ahorra, pasar a `true`.
