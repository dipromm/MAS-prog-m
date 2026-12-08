# Proyecto magic: sistema multiagente (MAS-prog-m)

Dec 4, 2026 · @Mario Merino Martin

Un orquestador en Python, sin IA, recorre el timeline paso a paso y lanza una sesión nueva de Claude Code por rol: Opus planifica y revisa, Sonnet implementa, y el script hace git, tests y CI. Tú contestas desde el móvil por un bot de Telegram y fusionas cada fase desde la app de GitHub. Vive en `C:\Proyectos\MAS-prog-m` y trabaja sobre `C:\Proyectos\magic`.

## Cómo funciona

&#91;embedded content: ciclo de un paso · 7 etapas, 2 bucles\]

Si las puertas fallan, Haiku resume el error y el implementador vuelve a intentarlo. Si el revisor rechaza dos veces, el paso pasa a la caja de Telegram. Tras cada paso, el orquestador coge el siguiente cuyas dependencias estén hechas.

## Agentes y modelos

Cinco roles, cada uno en una sesión nueva de `claude -p` que no hereda nada de la anterior. Se pasan el trabajo por ficheros pequeños, no por conversación. Lo que no necesita juicio lo hace el orquestador y no gasta tokens.

| Rol | Modelo | Qué recibe | Qué entrega | Herramientas |
| --- | --- | --- | --- | --- |
| Orquestador | ninguno (Python) | timeline, estado, política | ramas, commits, PR, avisos al móvil | git, gh, tests, Telegram |
| Planificador | Opus | ficha del paso, CLAUDE.md, árbol de ficheros | `plan.md`: tests a escribir, ficheros, riesgos, o una pregunta para ti | solo lectura |
| Implementador | Sonnet | ficha, `plan.md`, skills bajo demanda | código y tests en la rama del paso | editar, Bash con lista permitida |
| Resumidor de fallos | Haiku | las últimas 200 líneas de un fallo, ya recortadas | 10 líneas: qué falla y dónde | ninguna |
| Revisor | Opus | ficha, diff, salida de las puertas | `review.json`: aprobado o lista de cambios | solo lectura |

El revisor no ve el plan ni la conversación del implementador, solo el resultado: así no da por bueno lo que el implementador se contó a sí mismo. Si pide cambios, el implementador vuelve con esa lista, como mucho dos veces; a la tercera, te pregunta.

## Eficiencia de tokens

La mayor parte del ahorro viene de que cada agente vea poco y de que el script haga todo lo mecánico. La calidad la mantienen las puertas automáticas y el revisor, no el tamaño del contexto.

- **Una ficha por paso.** Un parser convierte el timeline en `plan/steps/F3-5.md`, de unos 500 tokens cada una. Ningún agente lee el timeline entero ni los documentos de diseño enteros.
- **Referencias por sección.** Los documentos de diseño se exportan a `plan/ref/` partidos por sección. La ficha dice qué sección leer («Esquema v2, Forma canónica») y el agente abre solo esa.
- **Sesiones nuevas.** Cada rol empieza en limpio, así que no se paga el historial de pasos anteriores.
- **Prefijo fijo.** El prompt de sistema de cada rol es idéntico en todos los pasos y lo variable va al final, para aprovechar la caché de prompts.
- **Sin servidores MCP.** Las sesiones del piloto arrancan con `--strict-mcp-config` y una configuración vacía: las definiciones de herramientas que no se usan también cuestan tokens.
- **Salida de tests recortada.** Comandos envoltorio (`mas-test`, `mas-check`) que solo imprimen los fallos. CLAUDE.md dice que se usen en lugar de `pytest` o `cargo test` a pelo.
- **El modelo justo.** Opus solo para planificar y revisar, que son salidas cortas; Sonnet para escribir código; Haiku para resumir logs.
- **Límites por paso.** `--max-turns` y un presupuesto por rol. Cada sesión se lanza con `--output-format json` y su uso va a `ledger.csv`. Si un paso se pasa, se para y te avisa.
- **CLAUDE.md corto.** Menos de 150 líneas en el repo; lo demás vive en skills que se cargan solo cuando hacen falta.

## Hooks, skills y guardarraíles

Hooks, skills y prompts de rol van en un plugin local, `MAS-prog-m/plugin/`, que el orquestador carga con `--plugin-dir` y `--settings`. Así el repo de magic no se ensucia, y el paso F1-1 sigue creando sus propios guardarraíles dentro del repo.

| Pieza | Tipo | Qué hace |
| --- | --- | --- |
| `guard.py` | hook PreToolUse (Bash) | Bloquea push, merge, rebase, tag, `reset --hard`, `clean`, `branch -D`, `--force` y leer `.env`. Git solo lo toca el orquestador. |
| `protect.py` | hook PreToolUse (Edit, Write) | Bloquea `data/`, `IA_OWL/`, `IA_JSON/`, `mazos/bloomburrow_jsonld/`, `.github/` y el propio plugin. |
| `format.py` | hook PostToolUse (Edit, Write) | `rustfmt` o `ruff format` sobre el fichero tocado, sin imprimir nada si va bien. |
| `stop_gate.py` | hook Stop | Antes de que el implementador termine, ejecuta `mas-check` rápido. Si falla, devuelve el fallo recortado y le obliga a seguir. Respeta `stop_hook_active` para no entrar en bucle. |
| `step-protocol` | skill | Rama, test primero, criterio de hecho, cómo dejar `questions.md` en vez de adivinar. |
| `mtg-rules` | skill | Busca una regla del reglamento por número y devuelve el texto literal. Se reutiliza la de F1-1. |
| `rust-engine` | skill | Estructura de crates, PyO3 y maturin, convenciones. Se escribe al empezar F2. |
| `scenario-authoring` | skill | Formato YAML de escenarios y cómo citar la regla. Se escribe en F1-3. |
| `review-checklist` | skill | Lo que mira el revisor: criterio de hecho, tests que de verdad prueban, nada debilitado, alcance del paso. |

Además de los hooks, las puertas del orquestador comprueban el diff: ningún `skip`, `xfail` ni `#[ignore]` nuevo, ningún assert borrado y ningún fichero protegido cambiado. Un hook se puede saltar con un comando raro; el diff final no.

## Tu input desde el móvil

Un bot de Telegram propio, que habla con el orquestador y no con Claude: es la opción recomendada. Te escribe cuando necesita algo, con botones para cada opción, y lee tus respuestas cada 30 segundos. No gasta tokens y funciona aunque no haya ninguna sesión de Claude abierta. Para revisar y fusionar el PR de cada fase usas la app de GitHub.

Cómo es una pregunta:

> **F3-6 · Maná y costes** · pregunta del planificador El timeline no dice si el pago automático debe preferir tierras que solo dan un color. ¿Qué hago? \[A: preferir monocolor\] \[B: el orden de la mano\] \[C: lo decido yo, pausa\]

Comandos del bot: `/status` (fase, paso y gasto de hoy), `/pause`, `/resume`, `/skip F3-6`, `/retry`, `/log F3-6` (resumen de 10 líneas) y `/budget`. Solo responde a tu chat: el ID va en una lista permitida y el token del bot en un `.env` fuera de los dos repos.

| Opción | Para qué sirve aquí | Por qué no es el canal principal |
| --- | --- | --- |
| Bot propio de Telegram (elegida) | Preguntas, avisos, pausa y estado | — |
| App de GitHub | Revisar y fusionar el PR de cada fase | Tu repo es público: las preguntas en issues se verían. Si quieres issues, que vayan a un repo privado aparte. |
| Remote Control de Claude Code | Entrar desde la app de Claude en una sesión local atascada y ver lo que pasa | Necesita una sesión interactiva abierta; el piloto usa sesiones sin pantalla. |
| Channels (Telegram o Discord) | Chatear con una sesión de Claude Code abierta | Está en vista previa, exige un login de claude.ai y la versión 2.1.80 o superior, y los mensajes enviados con la sesión cerrada se pierden. |

Para que todo esto funcione sin ti, el PC de casa tiene que estar encendido, sin suspensión, y con el orquestador corriendo en una ventana de `tmux` dentro de WSL2.

## Política por paso

Cada paso del timeline lleva una clase en `plan/policy.yaml`, y la clase decide cuándo te escribe. Por defecto un paso es `auto`. Tu input queda en una respuesta por fase, más las excepciones de esta tabla.

| Clase | Qué hace el piloto | Pasos (propuesta inicial) |
| --- | --- | --- |
| `auto` | Lo hace entero y solo te avisa al terminar la fase | La mayoría de F1, F2, F3, F4, F7 y F9 |
| `critical` | Te enseña el plan y espera tu OK antes de implementar | F2-0 (ajustes de F1), F2-2 (workspace y bindings), F3-3 (estado y determinismo), F3-14 (borrar v1), F7-5 (OWL generado), F8-1 (orquestador) |
| `training` | Prepara el entreno y lo comprueba con `--help` y una ejecución de 1 minuto. Te pide OK para lanzarlo y vigila las métricas | F4-7, F5-3 a F5-7, F6-4, F9-3 |
| `manual` | Se salta el paso, te manda la ficha y espera a que lo marques hecho | F1-0, F5-1, F5-2 (otras máquinas), F10-4 (licencia y publicar) |

También te escribe, sea cual sea la clase, cuando:

- el planificador deja una pregunta porque la ficha es ambigua;
- el revisor rechaza dos veces seguidas;
- un paso se pasa de su presupuesto o la CI falla tres veces;
- se acaba el límite de uso de la suscripción (te dice a qué hora sigue);
- termina una fase y el PR a `main` está listo para que lo fusiones.

## Estructura de MAS-prog-m

Uso la carpeta que ya existe, `C:\Proyectos\MAS-prog-m`, que ahora está vacía. Si prefieres el nombre `mas-prog-magic`, solo cambia la ruta en `config.yaml`. Es un repo git propio y privado, aparte del de magic.

```
MAS-prog-m/
  CLAUDE.md              mapa para construir el propio MAS
  config.yaml            rutas, modelos, presupuestos, intervalo de Telegram
  .env                   token del bot y tu chat ID (no se versiona)
  mas/                   el orquestador (Python 3.13)
    cli.py               run | status | step <id> | pause | resume
    timeline.py          timeline.md -> fichas y dependencias
    state.py             estado de cada paso en SQLite
    runner.py            lanza claude -p por rol y registra el uso
    gates.py             tests, clippy, criterio de hecho, análisis del diff
    gitops.py            ramas, commits, push de la rama, PR, CI con gh
    loop.py              máquina de estados del paso y de la fase
    telegram.py          avisos, preguntas con botones, comandos
  plugin/                se carga con --plugin-dir
    hooks/               guard, protect, format, stop_gate
    skills/              step-protocol, review-checklist, ...
    roles/               planner.md, implementer.md, reviewer.md, summarizer.md
    settings.json        permisos de las sesiones del piloto
  bin/                   mas-test, mas-check (salida recortada)
  plan/
    timeline.md          exportado del doc del timeline
    policy.yaml          clase de cada paso
    steps/               una ficha por paso, generadas
    ref/                 documentos de diseño partidos por sección
  runs/<paso>/           plan.md, review.json, questions.md, logs
  ledger.csv             tokens y coste por sesión
  tests/                 con un claude falso para no gastar al probar
```

## Plan de construcción con Claude Code

Diez hitos, cada uno en una sesión de Claude Code abierta en `MAS-prog-m`, con una rama por hito y el test primero. Hasta M8 el orquestador se prueba con un `claude` falso, así que construirlo apenas gasta. En cada hito: modo plan (Shift+Tab), pega el prompt, revisa el plan y deja que lo ejecute.

- [ ] **M0 · Preparación (a mano, unos 30 minutos)**

  Instala Python 3.13, git, `gh`, Rust y `tmux` en WSL2, y comprueba `claude --version`. Haz `gh auth login` y crea el repo privado `MAS-prog-m`. Crea un bot con @BotFather, guarda su token y saca tu chat ID. Exporta el timeline y el plan de máximo rendimiento a Markdown en `plan/`. Quita la suspensión del PC.

  Hecho cuando: `claude -p 'di ok' --model sonnet` responde desde WSL2 y `gh repo view` muestra el repo.
- [x] **M1 · CLAUDE.md, esqueleto y estado**

  Prompt: «Lee la sección Estructura de MAS-prog-m de este plan (abajo). Crea CLAUDE.md de menos de 80 líneas (qué es, comandos, convenciones: Python 3.13, pytest, test primero, nunca llamar al claude real en los tests), pyproject.toml, config.yaml y el paquete mas/ con cli.py y state.py (SQLite: paso, estado, intentos, coste).»

  Hecho cuando: `python -m mas status` funciona con la base vacía y `pytest` está en verde.
- [x] **M2 · Parser del timeline y política**

  Prompt: «Escribe mas/timeline.py: lee plan/timeline.md y saca cada paso (id, fase, título, Objetivo, Contexto, Qué hacer, Ficheros, Hecho cuando, Depende de, marca pipeline) a plan/steps/\<id>.md. Resuelve dependencias, detecta ciclos y crea plan/policy.yaml con las clases de la sección Política por paso. Parte también los docs de diseño en plan/ref/ por sección.»

  Hecho cuando: salen 64 fichas más las de F0, F0 queda hecha, y `python -m mas next` devuelve F1-1.
- [x] **M3 · Runner de Claude**

  Prompt: «Escribe mas/runner.py: lanza claude -p por rol con --model, --max-turns, --output-format json, --plugin-dir plugin, --settings plugin/settings.json, --strict-mcp-config, --allowedTools según el rol y el prompt de plugin/roles/\<rol>.md más la ficha al final. Guarda uso y coste en ledger.csv, aplica un timeout, y si detecta el límite de uso espera hasta la hora de reinicio. Pruébalo con un claude falso en tests/fake\_claude.py.»

  Hecho cuando: los tests cubren éxito, timeout, límite de uso y presupuesto superado.
- [x] **M4 · Plugin: hooks, skills y roles**

  Prompt: «Crea plugin/ con los hooks guard.py, protect.py, format.py y stop\_gate.py, las skills step-protocol y review-checklist, los cuatro prompts de rol y settings.json, según la sección Hooks, skills y guardarraíles. Cada hook con tests de comandos permitidos y bloqueados, también con rutas de Windows.»

  Hecho cuando: `git push`, `git reset --hard` y una edición en `data/` se bloquean en los tests, y un `cargo test` normal pasa.
- [x] **M5 · Puertas y git**

  Prompt: «Escribe mas/gates.py y mas/gitops.py. Puertas: mas-check (formato, lint, tests rápidos), el comando de Hecho cuando de la ficha, y el diff contra la rama de fase (sin skip, xfail ni #\[ignore\] nuevos, sin asserts borrados, sin ficheros protegidos). Git: rama phase/\<fase> y step/\<id>, commit con el formato del repo, push solo de ramas step y phase, PR de fase a main y espera de la CI con gh run watch. Nunca merge a main. Crea bin/mas-test y bin/mas-check, que solo imprimen fallos.»

  Hecho cuando: los tests sobre un repo temporal cubren cada puerta y `gitops` se niega a tocar main.
- [x] **M6 · Bucle del paso y de la fase**

  Prompt: «Escribe mas/loop.py con la máquina de estados del diagrama: preparar, planificar, (OK si es critical), implementar, puertas, resumir fallos con Haiku, revisar, corregir como mucho 2 veces, commit, CI, hecho. Al acabar una fase, abre el PR y espera a que lo fusione. Reanuda tras un corte desde el último estado guardado.»

  Hecho cuando: con el claude falso, una fase de 3 pasos de prueba llega al PR, y matar el proceso a mitad y relanzarlo continúa donde estaba.
- [x] **M7 · Bot de Telegram**

  Prompt: «Escribe mas/telegram.py con la Bot API por long polling (sin librerías pesadas): avisos, preguntas con botones que leen runs/\<id>/questions.md, los comandos de la sección Tu input desde el móvil y lista permitida de chat ID. La respuesta pasa al planificador como contexto del siguiente intento.»

  Hecho cuando: los tests con la API simulada pasan, y en real `/status` responde en el móvil.
- [x] **M7b · Créditos de API primero**

  Prompt: «El runner gasta primero los créditos de la API (`MAS_ANTHROPIC_API_KEY` de `.env`, solo al proceso de claude) y, si el saldo se agota, relanza la misma sesión con la suscripción y avisa; `/credit on` reactiva la clave. El ledger anota `paid_with`.»

  Hecho cuando: con el claude falso el error de saldo cambia a la suscripción sin intervención, y en real una sesión sale por la API y el ledger anota `api`.
- [x] **M8 · Ensayo**

  Primero en seco, sobre una copia de magic (`git worktree add ../magic-ensayo`): F1-2 de principio a fin con el claude real. Mira `ledger.csv` y ajusta presupuestos, `--max-turns` y prompts de rol. Luego en real, vigilado, F1-1 a F1-5. Después, sin vigilar.

  Hecho cuando: F1 cierra con un PR que fusionas y tu único input han sido respuestas en Telegram.
- [ ] **M9 · Cerrar el círculo**

  Cambia F1-0 del timeline para que apunte a MAS-prog-m en vez de a `tools/autopilot` (esa rama no existe en tu repo local). Añade al `CLAUDE.md` de magic una línea: el piloto vive fuera del repo y trabaja por ramas `step/*`.

  Hecho cuando: el timeline y el `CLAUDE.md` de magic describen el sistema que existe.

## Riesgos y límites

- **«A la perfección» no lo garantiza ningún agente.** Lo que sí garantiza el sistema es que nada entra sin pasar tests, el criterio de hecho y un revisor independiente, y que main solo cambia con tu merge.
- **Límite de la suscripción.** F3 tiene 16 pasos grandes. El piloto espera al reinicio en vez de fallar, pero F3 puede llevar días. `ledger.csv` te dice cuánto cuesta cada fase para planificarlo.
- **Fichas vagas.** Los pasos de F5, F6 y F9 dependen de resultados que aún no existen. El planificador debe preguntarte antes que inventar, y la skill step-protocol lo dice expresamente.
- **Windows y WSL2.** El piloto corre en Linux y la CI prueba Windows. Lo que solo falle en Windows aparecerá en la CI, no en local: la puerta de CI es obligatoria antes de dar un paso por hecho.
- **Repo público.** Ni preguntas, ni logs, ni el ledger van al repo de magic: viven en MAS-prog-m, que es privado.
- **Entrenos.** El piloto nunca lanza uno largo sin tu OK, como ya dice el `CLAUDE.md` de magic.

## Fuentes

- [Channels de Claude Code](https://code.claude.com/docs/en/channels): requisitos y configuración de Telegram y Discord.
- [Proyecto magic: timeline paso a paso (v2, Rust)](https://claude.ai/artifact/KGR6S4cS1D6rLmYQwRtrxK) y [plan de máximo rendimiento (Rust)](https://claude.ai/artifact/Tgxa8YRxWTz7npM8MmBy2i).
