# Proyecto magic: timeline paso a paso (v2, Rust)

Dec 4, 2026 · @Mario Merino Martin

## Cómo usar este documento

Son 65 pasos nuevos en 10 fases, más la F0, que ya está hecha. Este timeline sustituye al de 55 pasos a partir del 4/12. Desde F1-0, los pasos los ejecuta el piloto automático (tools/autopilot): Opus planifica y revisa, Sonnet implementa, y tú solo intervienes en preguntas ambiguas, pasos críticos, entrenos y al cerrar cada fase. Cada paso sigue escrito para que puedas pedirme su prompt a mano si hace falta. Si un paso se queda corto o algo falla, me lo dices y ajustamos el plan.

**Formato de cada paso**

- **Objetivo:** qué queda hecho, en una frase.
- **Contexto:** por qué hace falta y de dónde sale.
- **Qué hacer:** el trabajo concreto.
- **Ficheros:** dónde se toca.
- **Hecho cuando:** el criterio de aceptación y el comando que lo comprueba.
- **Depende de:** los pasos que tienen que estar antes.
- Una casilla para marcarlo al terminar.

Los pasos marcados `[pipeline]` construyen piezas que el pipeline de agentes reutilizará en F8.

**Documentos de referencia**

- [Plan de máximo rendimiento (Rust)](https://claude.ai/artifact/Tgxa8YRxWTz7npM8MmBy2i): por qué Rust, el algoritmo, qué tomamos de manabot, el hardware y los objetivos medibles.
- [Análisis completo y plan de desarrollo](https://claude.ai/artifact/HSB8w4JwhbE9LmZdSU3eAx): los fallos verificados (E1–E5, R1–R5, O1–O4 y T1–T3).
- [Esquema de cartas v2](https://claude.ai/artifact/NLFuvwFfbxQ4GA5XR1C1it): el formato de carta, los puntos de regla y la guía de JSON-LD y OWL. Lo que dice de Pydantic pasa ahora a tipos de Rust.
- [Pipeline de agentes](https://claude.ai/artifact/BVEWQzm2TSnkKeqVvha2JK): etapas, roles, revisiones, guardias, skills y hooks.
- [manabot](https://github.com/loopflowstudio/manabot): consulta de diseño. Licencia MIT; se toman ideas citándolas, no su código.

**Reglas para todas las sesiones**

- Una rama por paso (step/\<id>) sobre una rama por fase (phase/\<fase>). Nada llega a main sin tu OK: cada fase termina en un PR que fusionas tú.
- Primero el test que falla y después el código.
- El código nuevo va en inglés (Rust, `rl/`, `translator/`, `pipeline/`). El español se queda en lo existente hasta que se borre.
- Cada paso deja la CI en verde en Linux y Windows.
- El motor de Python (`reglas/`) queda congelado: no se arregla ni se amplía, y se borra en F3-14.

## Mapa

El núcleo en Rust (F3) es el centro: el entreno, el traductor y Commander no empiezan hasta que esté.

&#91;embedded content: mapa · 11 fases, 64 pasos, tres pistas tras F3\]

Si trabajas solo, el orden natural es F1 a F5, después F7 y F8, y después F6 y F9. La identidad visual (F10-1) se puede hacer cuando te apetezca cambiar de tarea. El traductor (F7) puede avanzar mientras corren los entrenos largos de F5.

## F0 · Base del repositorio (hecha)

Terminada el 4/12: todo el código está en `main`, el estado anterior tiene la etiqueta `v0-antes-de-v2` y la CI está en verde. El detalle de cada paso está en el timeline anterior.

- [x] F0-1 · Fusionar la rama y guardar el trabajo local
- [x] F0-2 · Copia de seguridad de datos y modelos (`data/MANIFEST.json`)
- [x] F0-3 · Entorno reproducible (`pyproject.toml`)
- [x] F0-4 · Tests con pytest y CI
- [x] F0-5 · Azar por partida
- [x] F0-6 · Archivar el motor legado
- [x] F0-6b · Quitar emojis del código
- [x] F0-7 · CLAUDE.md

## F1 · Especificación ejecutable

Define qué tiene que hacer el motor antes de escribir una línea de Rust: eventos, escenarios e invariantes, en ficheros que no dependen del lenguaje. Criterio de fase: la CI valida todos los escenarios contra su esquema y cada uno cita su regla.

### F1-0 · Piloto automático

**Objetivo.** Que el timeline se ejecute solo, paso a paso, y que tú solo intervengas en lo crítico.

**Contexto.** Construido el 4/12 en la rama `step/F1-0-autopilot` (`tools/autopilot`, con 10 tests de extremo a extremo). Opus planifica y revisa, Sonnet implementa, y un script hace todo lo de git. Solo te pregunta por issues de GitHub lo ambiguo, los pasos críticos y los entrenos, y cada fase acaba en un PR a `main` que fusionas tú. Este paso se hace a mano: el piloto se salta a sí mismo.

**Qué hacer.**

- Revisar y fusionar la rama del piloto.
- Preparar la máquina que lo ejecuta (un PC de casa con WSL2): Claude Code con la sesión de tu suscripción, `gh` con `gh auth login` y el proyecto instalado.
- Exportar este doc a Markdown y guardarlo como `plan/timeline.md`.
- Primera ejecución vigilada con `python -m tools.autopilot run`, que empieza por F1-1.

**Ficheros.** `tools/autopilot/`, `.gitignore`, `pyproject.toml`.

**Hecho cuando.** `python -m tools.autopilot status` lista todas las fases y pasos con F0 hecha, y el piloto completa F1-1 de principio a fin con un único OK tuyo.

**Depende de.** F0.

- [ ] Terminado

### F1-1 · Guardarraíles de Claude Code y skill de reglas

**Objetivo.** Que Claude Code no pueda hacer push, merge ni nada destructivo sin preguntarte, y que consulte el reglamento real.

**Contexto.** Hoy esas reglas solo viven en el prompt y en `CLAUDE.md`. La skill `msmorgan/mtg-rules` (MIT, solo Python estándar en uso) cita y comprueba reglas del reglamento, pero no dice nada de Windows.

**Qué hacer.**

- `.claude/settings.json` con `ask` para `git push`, `git merge`, `git rebase` y `git tag`, y `deny` para `git reset --hard`, `git clean`, `git branch -D`, `git push --force` y la lectura de `.env`.
- Instalar `msmorgan/mtg-rules` y probarlo en Windows. Antes de activar sus hooks (`UserPromptSubmit` y `PostToolUse`), leerlos. Si no funciona en Windows, escribir una skill propia mínima que descargue el reglamento y lo busque por número.
- Actualizar `CLAUDE.md` al plan nuevo: 11 fases, Rust y enlace a este timeline.

**Ficheros.** `.claude/settings.json`, `.claude/skills/` (si es propia), `CLAUDE.md`.

**Hecho cuando.** Un `git push` pide confirmación, un `git reset --hard` se rechaza, y preguntar por la regla 103.8a devuelve su texto literal.

**Depende de.** F0.

- [ ] Terminado

### F1-2 · Vocabulario de eventos `[pipeline]`

**Objetivo.** La lista cerrada de eventos que emitirá el motor, con sus campos, pensada para N jugadores.

**Contexto.** Los eventos son la base de los escenarios, los disparadores, las repeticiones y Godot. Hoy no existen: `mesa_api.py` reconstruye lo que pasó comparando fotos del estado.

**Qué hacer.**

- `spec/events.yaml`, en inglés: `ZoneChange`, `DamageDealt`, `LifeChanged`, `Tapped`, `Untapped`, `CounterAdded`, `CounterRemoved`, `SpellCast`, `AbilityActivated`, `TriggerPut`, `Resolved`, `StepBegins`, `PriorityPassed`, `AttackerDeclared` (con el jugador o planeswalker atacado), `BlockerDeclared`, `CardDrawn`, `TokenCreated`, `PlayerLost` y `GameOver`.
- Para cada evento: sus campos, quién lo emite y su abreviatura si la tiene (`Enters`, `Dies`, `Leaves`).
- Un JSON Schema del propio fichero.

**Ficheros.** `spec/events.yaml`, `spec/events.schema.json`.

**Hecho cuando.** El fichero valida contra su esquema en la CI, y cada cambio de estado de los que hace hoy `reglas/` tiene su evento.

**Depende de.** F1-1.

- [ ] Terminado

### F1-3 · Formato de escenarios `[pipeline]`

**Objetivo.** Escribir tests de reglas como datos: estado inicial, acciones y eventos esperados.

**Contexto.** Es la especificación ejecutable que usarán el motor en Rust (F3-4) y cada bloque del pipeline. El formato está en el documento del pipeline, sección «Ficheros y formatos».

**Qué hacer.**

- Formato YAML con `players` (de 2 a 4), `setup` por jugador (mano, campo, biblioteca, vidas; `test_creature: "3/3"` para criaturas de prueba), `actions`, `expect_events` (exacto o subsecuencia ordenada), `expect_state` y `rule` (número del reglamento).
- Su JSON Schema y un script que valide todos los escenarios en la CI.
- Tres escenarios de ejemplo.

**Ficheros.** `spec/scenario.schema.json`, `scenarios/`, `scripts/validate_scenarios.py`.

**Hecho cuando.** La CI valida los tres ejemplos, y un escenario mal escrito da un error que dice el fichero, la ruta y qué falta.

**Depende de.** F1-2.

- [ ] Terminado

### F1-4 · Escenarios de reglas

**Objetivo.** Todo lo que el núcleo v2 tiene que cumplir para el starter, escrito como escenarios.

**Contexto.** Incluye los fallos verificados del análisis: R1 (quien empieza roba en su primer turno), R2 (el daño solo se limpia en las criaturas del jugador activo), R3 (pago de maná voraz), R4 (el atacante pega al jugador si el bloqueador se va) y R5 (arrollar no descuenta el daño ya marcado).

**Qué hacer.**

- Un escenario por fallo R1–R5.
- Al menos uno por palabra clave del starter: Reach, Flying, Vigilance, Haste, Prowess, Trample, Enchant, Equip y Offspring.
- Casos de pago de maná, limpieza, mulligan de Londres, pila y respuestas, y un escenario a 3 jugadores de prioridad y ataque.
- Cada escenario cita su regla, comprobada con la skill de F1-1.

**Ficheros.** `scenarios/rules/`, `scenarios/keywords/`.

**Hecho cuando.** Hay al menos 30 escenarios válidos, y cada uno cita una regla que existe.

**Depende de.** F1-3.

- [ ] Terminado

### F1-5 · Invariantes y protocolo de benchmark `[pipeline]`

**Objetivo.** Qué tiene que cumplirse siempre, y cómo se mide la velocidad, antes de que exista el motor.

**Contexto.** El fuzz y el benchmark de F3 son dos de las puertas automáticas del pipeline. La cifra del motor actual (74 pasos/s con observación) es la referencia de partida.

**Qué hacer.**

- `spec/invariants.md`, para N jugadores: las cartas de cada jugador se conservan sumando todas sus zonas (más las fichas); tras las acciones de estado ninguna criatura tiene daño letal; la pila está vacía al cambiar de paso; un jugador con 0 vidas o menos ha perdido; misma semilla, mismo registro de eventos; toda acción ofrecida se puede completar.
- `spec/benchmark.md`: mazos, semillas, número de decisiones y métricas (decisiones/s con y sin observación, partidas/s, escalado con hilos).
- Medir el motor de Python con ese protocolo y guardar la cifra.

**Ficheros.** `spec/invariants.md`, `spec/benchmark.md`, `scripts/bench_v1.py`.

**Hecho cuando.** `python scripts/bench_v1.py` imprime las cifras del protocolo, y quedan guardadas en `spec/benchmark.md`.

**Depende de.** F1-3.

- [ ] Terminado

## F2 · Base de Rust

Pone el suelo del motor: un workspace que compila en Windows y Linux, y el esquema de carta v2 escrito como tipos de Rust. Criterio de fase: los seis ejemplos del esquema v2 validan y son canónicos desde Python y desde la línea de comandos.

### F2-0 · Ajustes de F1

**Objetivo.** Corregir antes de F3 lo que dejó F1.

**Contexto.** Revisión de F1: tres fallos de diseño de los que dependerá el motor de F3 y varios issues `low` del revisor.

**Qué hacer.**

- `ZoneChange` crea un id nuevo para el objeto (regla 400.7): campo en `spec/events.yaml`. `reglas/` está congelado: no se cambia su comportamiento.
- `DamageDealt.target` distingue jugador y permanente sin ambigüedad.
- El escalado de F1-5 usa una semilla distinta por hilo (base + índice), documentado en `spec/benchmark.md`.
- Estos issues `low`, solo los que sigan abiertos y cuesten poco:
  1. `test_mtg_rules_skill.py`: la consulta de 103.8 no comprueba código de salida ni contenido.
  2. `.claude/settings.json`: `cat .env` por Bash sigue permitido.
  3. Skill `mtg-rules`: en Linux puede no existir `python` (usar `python3`).
  4. `events.yaml`: la salida del combate en la limpieza no está documentada.
  5. `events.yaml`: `AttackerDeclared` y `BlockerDeclared` cubren solo `Adaptador._dispatch`.
  6. `scenario.schema.json`: documentar `start` y `description`.
  7. `validate_scenarios.py`: no valida el tipo de los campos de evento.
  8. `validate_scenarios.py`: no cruza con `players` los jugadores citados en acciones y eventos.
  9. `test_reglas_citadas_existen` es `slow` y la CI no lo ejecuta.
  10. El escenario de vigilance usa modo `exact` con un solo evento.
  11. `invariants.md`, invariante 5: `events.yaml` es el vocabulario, no el registro.
  12. `test_bench_v1.py` usa `__import__("os")`.
- Escribe `pr.md` en el directorio de trabajo del paso: issues `low` cerrados y dejados (con el motivo). MAS lo copia al PR de la fase.

**Ficheros.** `spec/`, `scripts/`, `scenarios/`, `tests/`, `.claude/`.

**Hecho cuando.** Hay tests nuevos en verde para los tres primeros puntos, y el PR lleva la lista de issues low cerrados y la de los que se dejan.

**Depende de.** F1.

- [ ] Terminado

### F2-2 · Workspace de cargo y bindings

**Objetivo.** El esqueleto del motor: tres crates que compilan y un módulo de Python que se importa.

**Contexto.** Así lo organiza managym: el motor como biblioteca, los bindings aparte y una herramienta de línea de comandos para escenarios, fuzz y benchmark.

**Qué hacer.**

- `Cargo.toml` de workspace con `crates/engine` (biblioteca, sin dependencias de Python), `crates/engine-py` (PyO3 y maturin, módulo `magic_engine`) y `crates/engine-cli`.
- `magic_engine.version()` y `engine-cli --version` como primera prueba.
- Integrarlo con `pyproject.toml` para que `pip install -e .` compile la extensión.
- Quitar `sandbox/` de la CI.

**Ficheros.** `Cargo.toml`, `crates/`, `pyproject.toml`, `README.md`.

**Hecho cuando.** En un entorno limpio, en Windows y en Linux, `pip install -e .[dev]` compila y `python -c "import magic_engine; print(magic_engine.version())"` funciona.

**Depende de.** F0.

- [ ] Terminado

### F2-3 · CI de Rust en Linux y Windows

**Objetivo.** Que cada push compile, formatee, revise y pruebe el código de Rust en los dos sistemas.

**Contexto.** Tu PC es Windows y la CI actual solo ejecuta pytest en Linux. Los fallos propios de Windows (rutas, MSVC) tienen que salir en la CI y no en tu máquina.

**Qué hacer.**

- Matriz `ubuntu-latest` y `windows-latest`: `cargo fmt --check`, `cargo clippy -- -D warnings`, `cargo test`, construcción de la rueda con maturin y `pytest -m fast`.
- Caché de cargo para que tarde poco.

**Ficheros.** `.github/workflows/ci.yml`.

**Hecho cuando.** La CI está en verde en los dos sistemas y tarda menos de 10 minutos con la caché caliente.

**Depende de.** F2-2.

- [ ] Terminado

### F2-4 · Tipos del esquema v2 en Rust `[pipeline]`

**Objetivo.** El esquema de carta v2 como tipos de Rust, que pasan a ser la única fuente de verdad del formato.

**Contexto.** Esquema v2, secciones «Estructura», «El lenguaje común», «Habilidades y bloques» y «Decisiones». Lo que allí se pensó en Pydantic se hace ahora con `serde`, y el JSON Schema se genera desde los tipos con `schemars`.

**Qué hacer.**

- Tipos para `Card`, `Face`, los cinco tipos de habilidad, objetivos, costes, referencias, filtros, cantidades y condiciones.
- Efectos como `enum` etiquetado por `do`, empezando por los bloques de las 39 cartas. `deny_unknown_fields` en todo.
- `engine-cli schema` escribe `schema/card.schema.json`, y la CI comprueba que el fichero está al día.
- `magic_engine.parse_card(json)` para Python.
- Los seis ejemplos del documento del esquema, pasados a `faces`, como tests.

**Ficheros.** `crates/engine/src/schema/`, `schema/card.schema.json`, `crates/engine-py/`.

**Hecho cuando.** Los seis ejemplos parsean, un campo inventado falla con un error que dice la ruta, y `schema/card.schema.json` se regenera igual con un comando.

**Depende de.** F2-3.

- [ ] Terminado

### F2-5 · Forma canónica, diff y validador `[pipeline]`

**Objetivo.** Que cada carta tenga una única forma correcta, que dos versiones se comparen por igualdad y que los errores de sentido se detecten.

**Contexto.** Esquema v2, sección «Forma canónica y validador». Es también el paso «Comparar» del pipeline.

**Qué hacer.**

- `canonicalize()`: orden de claves, listas ordenadas, sin valores por defecto, ids secuenciales y abreviaturas de eventos.
- Un diff por ruta entre dos cartas.
- Validación semántica: cada referencia existe y está donde tiene sentido, cada condición está en su sitio, y aviso de objetivos sin usar.
- Expuesto en Python (`magic_engine.canonicalize`, `validate`, `diff`) y en `engine-cli card check|diff`.

**Ficheros.** `crates/engine/src/schema/canonical.rs`, `crates/engine/src/schema/validate.rs`, `crates/engine-py/`, `crates/engine-cli/`.

**Hecho cuando.** `canonicalize(c) == c` para los ejemplos, y dos variantes escritas a mano de la misma carta quedan iguales tras canonicalizar.

**Depende de.** F2-4.

- [ ] Terminado

## F3 · Núcleo v2 en Rust

La fase central: el motor completo en Rust, para N jugadores, con las 39 cartas en v2, escenarios, fuzz, observación y entornos vectorizados. Al terminar se borra el motor de Python. Criterio de fase: todos los escenarios en verde, 1 millón de partidas de fuzz sin violaciones y 25 000 decisiones/s o más por hilo con observación.

Reglas propias de esta fase, tomadas de los principios de managym: una sola autoridad por regla; lo que se ofrece siempre se puede completar; en los reemplazos se separa lo que se propone de lo que pasa; y cada mecánica nueva trae un testigo mínimo que distinga el comportamiento correcto.

### F3-0 · Ajustes de F2

**Objetivo.** Cerrar antes del motor lo que dejó F2: la lectura de `.env` por Bash, el nombre de `DrawCards` frente al evento correspondiente y los `low` baratos de F2-4 y F2-5.

**Contexto.** Revisión de F2. La sesión no lee `runs/`: los issues van escritos aquí. `.github/` es ruta protegida y este paso no la toca: quedan fuera los `low` de la CI (fijar la versión de maturin y la doble compilación de la extensión).

**Qué hacer.**

- `.claude/settings.json` de magic: denegar la lectura de `.env` por Bash (`cat`, `type`, `head`, `tail`, `grep`, `less`...) sin bloquear `.env.example`. Es el issue 2 de F2-0, que quedó abierto.
- `DrawCards` (bloque del esquema) frente a `DrawCard` (evento de `spec/events.yaml`): un solo nombre por concepto, o la distinción documentada en `events.yaml` y en el tipo de Rust, con `schema/card.schema.json` regenerado. Un test ata el nombre de cada bloque con el del evento que produce.
- Issues `low` de F2-4, solo los que sigan abiertos y cuesten poco:
  1. `unknown_block_fails` solo comprueba `is_err`: que compruebe también que el error trae la ruta (`faces[0].abilities[0].effects[0]`) y el nombre del bloque inventado.
  2. `decode` en `crates/engine/src/schema/mod.rs` corta por `" at line "` y por `"@@"` del mensaje: si un valor del JSON los contiene, la ruta sale mal; documentarlo o endurecerlo.
  3. `schema_is_deterministic` solo compara dos salidas por `--stdout`: que compruebe también que esa salida es igual a `schema/card.schema.json`.
- Issues `low` de F2-5, solo los que sigan abiertos y cuesten poco:
  1. Documentar en `Filter.zone`, `Target.min/max` y `DealDamage.source` los valores por defecto que `canonicalize` omite (Battlefield, 1, self), para que el esquema generado los refleje.
  2. El ejemplo `fecund_greenshell.json` perdió `zone: Battlefield` sin que conste en un commit: anotarlo en `pr.md` y confirmar contra `plan/esquema-cartas-v2.md` que Battlefield es la zona por defecto del filtro (si no, dejarlo como pregunta).
  3. `test_validate_ok_and_error` solo mira `out[0]`: que busque una incidencia de nivel error en esa ruta, sin depender del orden.
- Escribe `pr.md` en el directorio de trabajo del paso: lista de issues `low` cerrados y de los dejados (con el motivo). MAS lo copia al PR de la fase.

**Ficheros.** `.claude/`, `spec/`, `schema/`, `crates/`, `tests/`.

**Hecho cuando.** Un test comprueba que `.claude/settings.json` deniega leer `.env` por Bash y permite `.env.example`; un test o validación ata el nombre de cada bloque del esquema con el del evento; `cargo test --workspace` y `python -m pytest -q` en verde; `pr.md` trae los issues cerrados y los que se dejan.

**Depende de.** F2-5.

- [ ] Terminado

### F3-1 · Bibliotecas

**Objetivo.** Lo que no es propio de una carta, definido una sola vez y cargado por el motor.

**Contexto.** Esquema v2: eventos (los de F1-2), palabras clave como datos, fichas como cartas completas y la lista cerrada de puntos de regla.

**Qué hacer.**

- `registry/keywords.yaml`: Reach, Flying, Vigilance, Haste, Prowess, Trample, Enchant, Equip y Offspring, cada una con su expansión sobre puntos de regla.
- `registry/tokens.yaml`: Rabbit 1/1 y Food como cartas completas.
- `registry/rule_points.md`: `CanBlock`, `BlockRequirement`, `CanAttack`, `SummoningSickness`, `AttackCost`, `CombatDamageStep`, `DamageAssignment`, `LethalDamage`, `DamageDealt`, `Destroy` y `CanBeTargeted`.
- El motor las carga y las valida con los tipos de F2-4.

**Ficheros.** `registry/`, `crates/engine/src/registry/`.

**Hecho cuando.** `engine-cli registry check` carga las bibliotecas sin errores, y una palabra clave con un punto de regla inventado falla.

**Depende de.** F2-5, F1-2, F3-0.

- [ ] Terminado

### F3-2 · Migrar las 39 cartas

**Objetivo.** Las 39 cartas del starter en v2, válidas y canónicas.

**Contexto.** Esquema v2, tabla «Migración desde v1». Los ficheros v1 siguen hasta F3-14.

**Qué hacer.**

- Un script de Python que convierta cada carta de `mazos/bloomburrow_jsonld/` siguiendo la tabla, y la valide con `magic_engine`.
- Revisar a mano las dudosas, sobre todo las que usaban `_clave_de_efecto`, `PREVIOUS_TARGET` o `condition_groups`.

**Ficheros.** `scripts/migrate_v1_v2.py`, `cards/`.

**Hecho cuando.** Las 39 cartas validan y son canónicas, y una tabla compara el tamaño de cada carta en v1 y v2.

**Depende de.** F3-1.

- [ ] Terminado

### F3-3 · Estado, zonas, eventos y determinismo `[pipeline]`

**Objetivo.** El estado de la partida para N jugadores, que solo cambia emitiendo eventos y que se repite exacto con la misma semilla.

**Contexto.** Es lo que hará posibles el fuzz, la búsqueda (que necesita copiar partidas exactas) y las repeticiones.

**Qué hacer.**

- `GameState` con jugadores, objetos con identidad por encarnación (un objeto que cambia de zona es otro), zonas y un RNG propio por partida, que se puede copiar.
- Todo cambio pasa por una función que emite el evento y lo anota en el registro.
- `clone()` exacto de la partida y un resumen (hash) del estado.

**Ficheros.** `crates/engine/src/state/`, `crates/engine/src/events.rs`.

**Hecho cuando.** Un test mueve cartas entre zonas con dos semillas: con la misma, registro y resumen idénticos; con distintas, no. Una copia evoluciona igual que el original.

**Depende de.** F3-1.

- [ ] Terminado

### F3-4 · Ejecutor de escenarios `[pipeline]`

**Objetivo.** Ejecutar los escenarios YAML de F1 contra el motor, para trabajar con test primero el resto de la fase.

**Contexto.** Desde aquí, cada paso de F3 empieza poniendo en verde sus escenarios.

**Qué hacer.**

- `engine-cli scenarios [ruta]`: monta la partida desde `setup`, ejecuta `actions` y compara contra `expect_events` y `expect_state`.
- Los escenarios que el motor aún no soporta se marcan con la fase que los cubrirá, y el informe los cuenta aparte.
- El mismo ejecutor, accesible desde pytest.

**Ficheros.** `crates/engine-cli/src/scenarios.rs`, `tests/test_scenarios.py`.

**Hecho cuando.** El ejecutor da un informe con verdes, rojos y pendientes, y un fallo dice el primer evento que difiere.

**Depende de.** F3-3, F1-4.

- [ ] Terminado

### F3-5 · Turnos, prioridad y pila para N jugadores

**Objetivo.** La estructura de la partida completa para 2 a 4 jugadores.

**Contexto.** Arregla R1 (quien empieza no roba en su primer turno) y R2 (el daño se limpia en todas las criaturas, en el paso de limpieza).

**Qué hacer.**

- Fases y pasos, prioridad en orden de turno, pila y resolución, acciones basadas en estado y mulligan de Londres.
- Las decisiones con una sola opción las resuelve el motor, sin preguntar.
- Un jugador que pierde abandona la partida y sus objetos salen (sección 800 del reglamento).

**Ficheros.** `crates/engine/src/flow/`.

**Hecho cuando.** Los escenarios de R1, R2, pila, mulligan y prioridad a 3 jugadores están en verde.

**Depende de.** F3-4.

- [ ] Terminado

### F3-6 · Maná y costes con una sola autoridad

**Objetivo.** Que una jugada pagable nunca salga como impagable, y que lo que se ofrece siempre se pueda pagar.

**Contexto.** R3: hoy el pago es voraz y con Blossoming Sands y Forest `{G}{W}` sale impagable. En managym, unificar comprobar y pagar arregló familias enteras de fallos.

**Qué hacer.**

- El pago como emparejamiento entre símbolos y fuentes: primero los colores y luego el genérico.
- La misma función para ofrecer, comprobar y pagar.
- Costes de girar, sacrificar y X.

**Ficheros.** `crates/engine/src/mana.rs`, `crates/engine/src/costs.rs`.

**Hecho cuando.** El escenario de R3 está en verde, y un test con 10 000 combinaciones aleatorias de fuentes y costes coincide con una búsqueda exhaustiva.

**Depende de.** F3-5.

- [ ] Terminado

### F3-7 · Registro de bloques y su API `[pipeline]`

**Objetivo.** Cada bloque en su fichero, declarado una vez, y sin poder tocar el estado salvo a través de la API.

**Contexto.** Esquema v2, «El registro de bloques». Es lo que permite al programador del pipeline tocar un solo fichero.

**Qué hacer.**

- Un trait `Block` (o una macro) que declare nombre, versión, tipo de parámetros, eventos que emite y capa si es continuo, con registro automático.
- La API para bloques: leer el estado y proponer eventos, nunca escribir directamente.
- Implementar los bloques que usan las 39 cartas, cada uno en `crates/engine/src/blocks/<block>.rs` con sus tests.

**Ficheros.** `crates/engine/src/blocks/`, `crates/engine/src/block_api.rs`.

**Hecho cuando.** Todos los bloques de las 39 cartas están registrados, y un test de compilación demuestra que un bloque no puede modificar el estado fuera de la API.

**Depende de.** F3-5.

- [ ] Terminado

### F3-8 · Intérprete: referencias, condiciones y disparos

**Objetivo.** Que el motor juegue cartas v2 con referencias con nombre, condiciones comprobadas en su momento y disparos.

**Contexto.** Sustituye la heurística `_clave_de_efecto` y `PREVIOUS_TARGET`. Esquema v2, «Referencias» y «Condiciones».

**Qué hacer.**

- Compilar cada carta al cargarla a un programa interno; durante la partida no se toca JSON.
- Resolver `self`, `you`, `opponent`, `each_opponent`, `t1`, `e1.result`, `event.object`, `attached`, `each` e `it`.
- El `if` de un disparo se comprueba al disparar y al resolver; el de un efecto, al resolver; el `while` de una estática, siempre.
- `for_each`, `optional` y `chooser`. Los disparos solo ven eventos ya ocurridos.
- Las cartas se preparan una sola vez por proceso (validar, expandir palabras clave desde la biblioteca, referencias a índices) y las partidas las comparten sin copiarlas (`Arc` o similar); cada partida solo guarda su estado.

**Ficheros.** `crates/engine/src/compile.rs`, `crates/engine/src/refs.rs`, `crates/engine/src/triggers.rs`.

**Hecho cuando.** Los escenarios de Rabid Gnaw, Fecund Greenshell y Alania's Pathmaker están en verde. Un test o benchmark comprueba que crear una partida nueva no vuelve a preparar las cartas.

**Depende de.** F3-7, F3-2.

- [ ] Terminado

### F3-9 · Capas, reemplazos y efectos continuos

**Objetivo.** Calcular las características por capas y soportar efectos de reemplazo y prevención.

**Contexto.** Esquema v2, «Capas» y «Mecánicas difíciles». «Entra girado» y «entra con contadores» son reemplazos.

**Qué hacer.**

- Una sola vista de características, por capa y marca de tiempo.
- Índices de fuentes de estáticas, con una comprobación en depuración que recalcula sin índices y compara.
- Reemplazos `modify`, `instead` y `prevent`: transforman el evento propuesto, se vuelven a comprobar y se anota cuáles se aplicaron.

**Ficheros.** `crates/engine/src/layers.rs`, `crates/engine/src/replacement.rs`.

**Hecho cuando.** Están en verde los escenarios de «entra girado», «entra con contadores», una prevención y una estática de +2/+2 combinada con un efecto hasta fin de turno.

**Depende de.** F3-8.

- [ ] Terminado

### F3-10 · Puntos de regla y combate

**Objetivo.** Que las palabras clave sean datos y que el combate, para N jugadores, pregunte a los puntos de regla.

**Contexto.** Arregla R4 (el atacante sigue bloqueado aunque el bloqueador se vaya) y R5 (arrollar descuenta el daño ya marcado).

**Qué hacer.**

- Los once puntos de regla.
- Expandir las palabras clave desde `keywords.yaml`.
- Declarar atacantes eligiendo jugador defensor; varios bloqueadores por atacante con orden de asignación; pasos de daño, incluido el de primer golpe.

**Ficheros.** `crates/engine/src/rule_points.rs`, `crates/engine/src/combat.rs`.

**Hecho cuando.** Los escenarios de R4, R5, cada palabra clave del starter y un ataque a dos jugadores distintos están en verde.

**Depende de.** F3-9.

- [ ] Terminado

### F3-11 · Fuzz y determinismo `[pipeline]`

**Objetivo.** Encontrar solo cualquier estado imposible en millones de partidas aleatorias.

**Contexto.** Los invariantes de F1-5. Es una de las puertas automáticas del pipeline.

**Qué hacer.**

- `engine-cli fuzz --games N --players 2|3|4`: acciones legales al azar y comprobación de los invariantes tras cada acción.
- Si falla: guardar la semilla y el prefijo exacto de acciones para repetirlo.
- 10 000 partidas en la CI y 1 millón en una tarea programada.

**Ficheros.** `crates/engine-cli/src/fuzz.rs`, `.github/workflows/nightly.yml`.

**Hecho cuando.** 1 millón de partidas, repartidas entre 2, 3 y 4 jugadores, sin violaciones, y un fallo provocado a propósito se reproduce desde su semilla.

**Depende de.** F3-10.

- [ ] Terminado

### F3-12 · Observación de entidades y acciones `[pipeline]`

**Objetivo.** Lo que ve cada asiento, como entidades, y cada acción apuntando a los objetos que nombra.

**Contexto.** Arregla O1–O4 del análisis. Lo hace el motor, así que la información oculta nunca llega a Python.

**Qué hacer.**

- Entidades sin tope fijo, con máscara: jugadores, permanentes, mano propia, cementerios, pila con fuente y objetivos, y la decisión pendiente.
- Cada carta lleva su secuencia de tokens de bloques, sacada de su programa compilado.
- Cada acción lleva su tipo y hasta dos objetos foco (jugadores incluidos), más X y el número de habilidad.
- Se escribe en buffers de NumPy preasignados, sin crear objetos de Python por paso.

**Ficheros.** `crates/engine/src/observation/`, `crates/engine-py/`.

**Hecho cuando.** En 10 000 partidas aleatorias ninguna decisión tiene dos acciones distintas con la misma codificación, y lo que ve un asiento no cambia al cambiar la mano del rival.

**Depende de.** F3-11.

- [ ] Terminado

### F3-13 · Entornos vectorizados, grabación y benchmark `[pipeline]`

**Objetivo.** Muchas partidas a la vez desde Python y la velocidad medida contra el objetivo.

**Contexto.** En manabot, pasar de 4 a 256 partidas en paralelo bajó el mismo entreno de unos 110 minutos a unos 5.

**Qué hacer.**

- `VectorEnv(n, threads)`: `reset` y `step` por lotes, con las partidas repartidas en hilos.
- Grabación: una fila por partida (semilla, mazos, acciones y resúmenes de estado), que se puede reproducir.
- `engine-cli bench` con el protocolo de F1-5, y aviso en la CI si la cifra baja más de un 20 %.

**Ficheros.** `crates/engine/src/vector.rs`, `crates/engine/src/record.rs`, `crates/engine-cli/src/bench.rs`.

**Hecho cuando.** El benchmark da 25 000 decisiones/s o más por hilo con observación, escala al menos al 80 % con 8 hilos, y una partida grabada se reproduce con el mismo resumen final.

**Depende de.** F3-12.

- [ ] Terminado

### F3-14 · Pasar todo a v2 y borrar v1

**Objetivo.** Que el proyecto use solo el motor en Rust.

**Contexto.** Hasta aquí han convivido `reglas/` y el motor nuevo. Godot sigue usando `mesa_api.py` hasta que la mesa web de F10-2 lo sustituya, ahora sobre `magic_engine`.

**Qué hacer.**

- Pasar `mesa_api.py` y los scripts que se mantienen a `magic_engine`.
- Borrar `reglas/`, `motor_prueba/` salvo lo que use Godot, `mazos/bloomburrow_jsonld/`, `mazos/build_bloomburrow_jsonld.py` y Tianshou.
- Actualizar `README.md` y `CLAUDE.md`.

**Ficheros.** `reglas/`, `motor_prueba/`, `mazos/`, `pyproject.toml`, `README.md`, `CLAUDE.md`.

**Hecho cuando.** Toda la CI está en verde sin v1, y la mesa de Godot juega una partida contra el motor nuevo.

**Depende de.** F3-13.

- [ ] Terminado

### F3-15 · Cobertura y estados de carta `[pipeline]`

**Objetivo.** Saber qué bloques faltan, qué cartas se pueden jugar y por qué no las demás.

**Contexto.** Pipeline, «Estados de una carta»: sin traducir, traducida, soportada y no soportada. Solo se juega con las soportadas.

**Qué hacer.**

- Informe por bloque (implementado o no, sus escenarios y las cartas que lo usan) y por carta (estado y bloques que le faltan).
- El cargador de mazos rechaza cualquier carta que no esté soportada y dice por qué.

**Ficheros.** `crates/engine-cli/src/coverage.rs`, `crates/engine/src/decks.rs`.

**Hecho cuando.** `engine-cli coverage` lista las 39 cartas como soportadas, y un mazo con una carta traducida pero sin bloques se rechaza con un mensaje claro.

**Depende de.** F3-14.

- [ ] Terminado

### F3-16 · Skills, plantilla de spec y hooks `[pipeline]`

**Objetivo.** Que tú y los agentes trabajéis con las mismas instrucciones y las mismas protecciones sobre el motor en Rust.

**Contexto.** Pipeline, «Herramientas para Claude Code y los agentes». phase.rs tiene una skill por tipo de pieza (`add-keyword`, `add-trigger`, `add-replacement-effect`…), y sirve de referencia.

**Qué hacer.**

- Skills `card-schema-v2`, `new-block` y `scenario-tests`, que se suman a la de reglas de F1-1. Incluyen los principios del motor de esta fase.
- Plantilla de spec, probada con tres bloques existentes.
- Hooks: rutas cerradas, ficheros sellados, `cargo fmt` al editar y `cargo test` más escenarios antes de terminar.
- Acortar `CLAUDE.md` para que apunte a las skills.

**Ficheros.** `.claude/skills/`, `.claude/settings.json`, `.claude/hooks/`, `specs/`.

**Hecho cuando.** Una sesión nueva de Claude Code añade un bloque de prueba siguiendo solo la skill `new-block`, y un hook bloquea una escritura fuera de su ruta.

**Depende de.** F3-7.

- [ ] Terminado

## F4 · Entrenador

El bucle de aprendizaje en PyTorch, escrito desde cero sobre el motor en Rust y sin Tianshou. Criterio de fase: el test de la señal en verde y un entreno corto que gana a aleatorio y a «siempre pasar» en las 4 combinaciones de asiento y mazo.

### F4-1 · Contrato del entorno y test de la señal

**Objetivo.** Garantizar que cada asiento aprende de su propia trayectoria, con su recompensa y su siguiente decisión.

**Contexto.** Fallos E1, E2 y E5 del análisis: la recompensa iba al jugador equivocado, el siguiente estado era del rival y el GAE cruzaba partidas. El test se queda como guardia para siempre.

**Qué hacer.**

- `rl/env.py`: envoltorio fino sobre `VectorEnv` que devuelve, por partida y por asiento, la observación, la máscara de acciones, la recompensa y el fin.
- Colector que separa las filas por asiento: la recompensa de una fila queda pendiente hasta que ese asiento vuelve a decidir (0) o termina la partida (±1).
- Test: en cada partida terminada, un asiento suma exactamente +1 y el otro −1, y la siguiente fila de cada trayectoria es siempre del mismo asiento.

**Ficheros.** `rl/env.py`, `rl/collect.py`, `tests/test_signal.py`.

**Hecho cuando.** El test pasa en 1 000 partidas aleatorias, también con 3 y 4 jugadores.

**Depende de.** F3-13.

- [ ] Terminado

### F4-2 · Red de entidades que lee bloques

**Objetivo.** La red de política y valor sobre la observación de F3-12.

**Contexto.** Plan Rust, «Algoritmo y red recomendados». Empieza con el tamaño que le bastó a manabot: ancho 64 y dos capas de atención.

**Qué hacer.**

- Proyección por tipo de entidad, más un codificador de carta sobre su secuencia de tokens de bloques (un transformer pequeño o una GRU).
- Atención entre entidades, con máscara de relleno.
- Cada acción se puntúa con sus rasgos y los de sus objetos foco; las ilegales se enmascaran.
- Cabeza de valor categórica (perder, empatar, ganar), con el valor como P(ganar) − P(perder).
- Opción para sustituir el codificador de bloques por un identificador de carta, para el experimento de F5-6.

**Ficheros.** `rl/model.py`.

**Hecho cuando.** Un lote real del entorno pasa por la red, las probabilidades de las acciones ilegales son 0, y la red sobreajusta un lote pequeño en un test.

**Depende de.** F4-1.

- [ ] Terminado

### F4-3 · Autojuego amortiguado

**Objetivo.** El algoritmo de aprendizaje de la receta de Ataraxos, tal y como lo adaptó manabot.

**Contexto.** Plan Rust, «Algoritmo». Referencia: `docs/learning.md` de manabot, citado en el código.

**Qué hacer.**

- GAE por trayectoria de cada asiento, sin descuento.
- Filtro: solo las filas con la ventaja absoluta en el 25 % superior (y al menos 0,01).
- Pérdida: recorte de PPO a 0,2, más KL a la política que jugó el lote (0,1), más KL al imán uniforme por tipo de acción con peso decreciente, más z-loss de los logits.
- Una pasada por lote, media móvil (EMA) de los pesos, y checkpoints con configuración, semilla y commit.
- Recompensa ±1 solo al final; los dos asientos aprenden.

**Ficheros.** `rl/learn.py`, `rl/train.py`, `configs/`.

**Hecho cuando.** `python -m rl.train --config configs/smoke.yaml` hace 20 iteraciones sin errores, y reanudar desde un checkpoint da exactamente los mismos pesos que no haber parado.

**Depende de.** F4-2.

- [ ] Terminado

### F4-4 · Métricas de entreno

**Objetivo.** Ver en cada iteración si la política aprende o colapsa, y dónde se va el tiempo.

**Contexto.** El entreno largo anterior no tenía visibilidad, y el colapso a «tierra y pasar» se descubrió al final.

**Qué hacer.**

- TensorBoard y JSONL: winrate por asiento, duración de partida, entropía, P(pasar) cuando había otra jugada legal, filas que sobreviven al filtro, pérdidas, KL, calibración del valor, decisiones/s y reparto entre recoger y aprender.

**Ficheros.** `rl/metrics.py`.

**Hecho cuando.** El entreno de prueba deja una gráfica por métrica en TensorBoard.

**Depende de.** F4-3.

- [ ] Terminado

### F4-5 · Rivales con versión

**Objetivo.** Rivales fijos contra los que medir, versionados para que las cifras no cambien solas.

**Contexto.** En manabot, reescribir su heurístico hizo que pasara de ganar el 18 % al 62 % contra el mismo checkpoint: cada Elo va atado a una versión.

**Qué hacer.**

- En Rust, para que sean rápidos: `random`, `pass` y `heuristic-v1` (lanza lo más caro que puede pagar, ataca cuando el intercambio es favorable y bloquea para no morir).
- Cada rival lleva su nombre y versión, y se puede usar en cualquier asiento con cualquier mazo.

**Ficheros.** `crates/engine/src/bots/`, `rl/opponents.py`.

**Hecho cuando.** `heuristic-v1` gana a `random` más del 90 % de las veces en las 4 combinaciones de asiento y mazo.

**Depende de.** F3-13.

- [ ] Terminado

### F4-6 · Evaluación

**Objetivo.** Medir la fuerza de un checkpoint sin que el asiento, el mazo o la suerte engañen.

**Contexto.** Sustituye a la evaluación de 40 partidas de `match_starter.py`.

**Qué hacer.**

- Partidas emparejadas: la misma semilla con los asientos cambiados.
- Las 4 combinaciones de asiento y mazo, con intervalos de Wilson del 95 %.
- Elo entre checkpoints y rivales, con el heurístico fijado en 1 000.

**Ficheros.** `rl/evaluate.py`.

**Hecho cuando.** `python -m rl.evaluate --a heuristic-v1 --b random --games 400` imprime la tabla de las 4 combinaciones con sus intervalos.

**Depende de.** F4-5.

- [ ] Terminado

### F4-7 · Entreno corto de comprobación

**Objetivo.** Confirmar que el bucle completo aprende y no colapsa.

**Contexto.** Una o dos horas en tu PC, con 256 partidas en paralelo.

**Qué hacer.**

- Entrenar con la configuración por defecto, sin maestro ni shaping.
- Evaluar con F4-6 contra `random` y `pass`.

**Ficheros.** Ninguno nuevo; resultados en `runs/`.

**Hecho cuando.** P(pasar con otra jugada legal) baja durante el entreno, y el checkpoint gana a `random` y a `pass` en las 4 combinaciones, con el intervalo por encima del 50 %.

**Depende de.** F4-4, F4-6.

- [ ] Terminado

## F5 · Entreno serio

El primer resultado de RL que mide algo de verdad, usando todos los PCs de casa como una sola máquina y alquilando solo si hace falta. Criterio de fase: 0,80 o más contra `heuristic-v1` en las 4 combinaciones, con intervalo del 95 %.

### F5-1 · Inventario y benchmark de las máquinas

**Objetivo.** Saber cuánto aporta cada ordenador y cuál hace de aprendiz.

**Contexto.** Hay cuatro: tu portátil, dos PCs en casa y el PC de tu novia. Jugar partidas tira de CPU y aprender tira de GPU, así que no importan lo mismo en cada máquina.

**Qué hacer.**

- Un script que instale el proyecto y ejecute `engine-cli bench` y una iteración de aprendizaje en GPU, y guarde CPU, núcleos, RAM, GPU, decisiones/s y conexión (cable o wifi).
- Elegir el aprendiz (la mejor GPU) y estimar las decisiones/s de todo el grupo.
- Con el PC de tu novia, preguntarle antes, y que solo trabaje cuando ella lo permita.

**Ficheros.** `scripts/machine_report.py`, `docs/machines.md`.

**Hecho cuando.** `docs/machines.md` tiene una fila por máquina con sus cifras, y el aprendiz está elegido.

**Depende de.** F4-7.

- [ ] Terminado

### F5-2 · Recolección distribuida en la red de casa

**Objetivo.** Que todos los PCs jueguen partidas para un único aprendiz, como si fueran una sola máquina.

**Contexto.** Jugar es más del 80 % del entreno y se reparte sin problema entre máquinas: es lo que hacen los sistemas grandes de autojuego. El algoritmo guarda las probabilidades de la política que jugó cada fila, así que tolera que un actor use pesos de una iteración anterior.

**Qué hacer.**

- Un proceso actor por máquina: motor en Rust, copia de la política en CPU y envío de trayectorias comprimidas al aprendiz por la red local.
- El aprendiz publica los pesos tras cada iteración; los actores los recogen al empezar la siguiente y descartan lo jugado con pesos de más de una iteración de antigüedad.
- Las máquinas entran y salen sin parar el entreno. Modo «prestado» para el PC de tu novia: prioridad baja, límite de núcleos y parada con un clic.
- Protocolo propio y simple (por ejemplo, ZeroMQ), sin Ray: tiene que funcionar bien en Windows.

**Ficheros.** `rl/distributed/`, `configs/cluster.yaml`.

**Hecho cuando.** Con todas las máquinas, las decisiones/s del grupo llegan al 80 % de la suma medida en F5-1, y apagar un actor a mitad de iteración no para ni corrompe el entreno.

**Depende de.** F5-1.

- [ ] Terminado

### F5-3 · Arranque con maestro (opcional)

**Objetivo.** Saber si empezar con un maestro ahorra tiempo de entreno.

**Contexto.** Kickstart de manabot: una pérdida extra hacia un maestro fijo, cuyo peso baja hasta cero.

**Qué hacer.**

- Kickstart con `heuristic-v1` como maestro.
- Comparar dos entrenos cortos con la misma semilla, con y sin maestro, por decisiones hasta ganar a `random` y `pass`.

**Ficheros.** `rl/learn.py`, resultados en `runs/`.

**Hecho cuando.** Hay una tabla con los dos resultados y una decisión sobre usarlo en F5-5.

**Depende de.** F5-2.

- [ ] Terminado

### F5-4 · Claude como rival de referencia

**Objetivo.** Un rival fuerte que no se entrena con nosotros, para medir contra algo externo.

**Contexto.** Claude Haiku 5.5, con razonamiento alto, ganó 51 de 100 partidas a la mejor política de manabot, a unos 0,37 $ por partida.

**Qué hacer.**

- Un agente que recibe la observación en texto y las acciones legales, y devuelve una acción legal, con un reintento y un registro de cada decisión.
- Modelo fijado por nombre, tope de gasto por partida y por campaña, y coste anotado.
- Probarlo con la suscripción (`claude -p`) y medir si los límites dan para 100 partidas; si no, por API.

**Ficheros.** `rl/agents/claude_agent.py`, `crates/engine/src/text_observation.rs`.

**Hecho cuando.** Juega 10 partidas contra `heuristic-v1` sin acciones ilegales, y se conocen el coste y el tiempo por partida.

**Depende de.** F4-6.

- [ ] Terminado

### F5-5 · Entreno largo

**Objetivo.** La política fuerte en 1 contra 1.

**Contexto.** En la red de casa, y alquilando GPU si el aprendiz se queda corto. Como escala de referencia, manabot llegó a 331 millones de decisiones en una L4.

**Qué hacer.**

- Entrenar con la configuración elegida, con checkpoints periódicos y Elo contra los anteriores y contra `heuristic-v1`.
- Parar y analizar si la curva se estanca antes de 0,80 contra el heurístico.
- Ficha del modelo: configuración, semilla, commit, decisiones, horas, máquinas y resultados.

**Ficheros.** Resultados en `runs/` y la ficha en `docs/models/`.

**Hecho cuando.** Un checkpoint llega a 0,80 o más contra `heuristic-v1` en las 4 combinaciones, con intervalo del 95 %.

**Depende de.** F5-2, F5-3.

- [ ] Terminado

### F5-6 · Experimento de generalización

**Objetivo.** Probar tu tesis por el lado del RL: una carta nueva hecha de bloques conocidos se juega bien sin reentrenar.

**Contexto.** Necesita más cartas que las 39 del starter. Si el traductor (F7) aún no ha dado bastantes, se hace con las que haya y se repite después.

**Qué hacer.**

- Separar cartas de entreno y de prueba, de forma que las de prueba solo usen bloques que también aparecen en entreno.
- Comparar la red que lee bloques con la que solo usa un identificador por carta (F4-2).
- Medir, contra `heuristic-v1`, la diferencia entre mazos con y sin cartas no vistas.

**Ficheros.** `experiments/generalization/`, resultados en `runs/`.

**Hecho cuando.** Hay una tabla con las dos redes en mazos vistos y no vistos, con intervalos.

**Depende de.** F5-5.

- [ ] Terminado

### F5-7 · Evaluación final en 1 contra 1

**Objetivo.** Las cifras que irán en el README y en la memoria.

**Contexto.** Rivales con versión, partidas emparejadas e intervalos.

**Qué hacer.**

- El mejor checkpoint contra `random`, `pass` y `heuristic-v1` (al menos 400 partidas por combinación) y contra Claude Haiku (100 partidas).
- Guardar un manifiesto con hashes de checkpoint, motor y mazos, para poder repetirlo.

**Ficheros.** `docs/models/`, `runs/`.

**Hecho cuando.** Hay una tabla final con intervalos, y se puede repetir desde el manifiesto.

**Depende de.** F5-4, F5-5.

- [ ] Terminado

## F6 · Búsqueda y creencias

Hacer que la política juegue mejor pensando durante la partida: las otras dos piezas de la receta de Ataraxos. Criterio de fase: con búsqueda, más del 50 % contra Claude Haiku 5.5, con intervalo del 95 %.

### F6-1 · Copias de partida y mundos posibles

**Objetivo.** Copiar una partida exacta y generar variantes coherentes con lo que sabe un asiento.

**Contexto.** La búsqueda prueba jugadas en copias de la partida. Como no se ve la mano rival, hay que muestrearla sin usar información que el asiento no tiene.

**Qué hacer.**

- Copia que conserva el trabajo pendiente, el historial y el RNG, a partir del `clone()` de F3-3.
- Muestreo de mundos: la mano y la biblioteca rivales, coherentes con lo público (cartas jugadas, tamaño de mano, lista del mazo si se conoce).

**Ficheros.** `crates/engine/src/search/worlds.rs`.

**Hecho cuando.** Una copia evoluciona igual que el original, y en 10 000 muestras ningún mundo contradice lo que el asiento ha visto.

**Depende de.** F5-5.

- [ ] Terminado

### F6-2 · Búsqueda espejo

**Objetivo.** Elegir mejor cada jugada probando candidatas en varios mundos muestreados.

**Contexto.** En manabot, la búsqueda espejo sumó entre 12,5 y 17,4 puntos con 4 a 16 mundos, y fue mejor y más barata que PUCT.

**Qué hacer.**

- Para cada jugada candidata, jugar hasta el final con la política en K mundos, y acercar la política a las que mejor salen.
- Parámetros: K, número de candidatas y tiempo máximo por decisión. Se reparte entre hilos y entre máquinas (F5-2).

**Ficheros.** `crates/engine/src/search/mirror.rs`, `rl/search.py`.

**Hecho cuando.** Hay una tabla de puntos ganados frente a la política sola con K = 4, 8 y 16, con intervalos y el tiempo por decisión.

**Depende de.** F6-1.

- [ ] Terminado

### F6-3 · Red de creencias

**Objetivo.** Muestrear la mano rival mejor que al azar.

**Contexto.** Es la tercera pieza de Ataraxos. En manabot aún no ha dado fuerza, así que es investigación: se mide y se descarta si no aporta.

**Qué hacer.**

- Una red que, desde lo que ve un asiento, predice qué cartas tiene el rival en mano, entrenada con partidas de autojuego.
- Usarla en el muestreo de F6-1 y comparar contra el muestreo uniforme.

**Ficheros.** `rl/belief.py`.

**Hecho cuando.** Hay una medida de calibración de la red y una tabla de la búsqueda con y sin creencias.

**Depende de.** F6-2.

- [ ] Terminado

### F6-4 · Evaluación con búsqueda

**Objetivo.** La cifra más fuerte del proyecto: la política con búsqueda contra los rivales y contra Claude.

**Contexto.** Mismo protocolo que F5-7.

**Qué hacer.**

- La mejor configuración de F6-2 y F6-3 contra `heuristic-v1` y contra Claude Haiku 5.5 (100 partidas o más).

**Ficheros.** `docs/models/`, `runs/`.

**Hecho cuando.** Hay una tabla con intervalos y el coste por partida, y la cifra contra Claude está por encima del 50 % o hay un análisis de por qué no.

**Depende de.** F6-3, F5-4.

- [ ] Terminado

## F7 · Traductor

Rehace el traductor sobre v2 y con Claude, validando cada carta con el motor en Rust, y genera la capa JSON-LD y OWL. Puede ir en paralelo con F4 a F6. Criterio de fase: las cifras del traductor medidas, las cartas cargadas como grafo y la curva de bloques medida en un set.

### F7-1 · Datos de cartas en local

**Objetivo.** Tener el texto Oracle de cualquier carta sin llamar a la red cada vez.

**Contexto.** Hoy solo está el de las 39 cartas, en `mazos/bloomburrow_oracle.json`.

**Qué hacer.**

- Un script que descargue el volcado de cartas Oracle de Scryfall y lo guarde fuera de git, con su hash en `data/MANIFEST.json`.
- Buscar por nombre, `oracle_id` o set.

**Ficheros.** `scripts/fetch_scryfall.py`, `translator/oracle.py`, `.gitignore`.

**Hecho cuando.** Se listan todas las cartas de Bloomburrow con su texto Oracle sin conexión.

**Depende de.** F3-15.

- [ ] Terminado

### F7-2 · Traductor v2

**Objetivo.** Un traductor que devuelva cartas v2 válidas y canónicas usando Claude con tu suscripción.

**Contexto.** Sustituye a `traduccion/agente_mtg_cli.py` (PoliGPT, ya sin acceso) y arregla T1–T3: el validador lo aceptaba todo, el prompt y el motor usaban nombres distintos y los errores solo se imprimían.

**Qué hacer.**

- El prompt se genera desde el registro de bloques y las bibliotecas, nunca a mano.
- Salida estructurada con `schema/card.schema.json`.
- Validación y forma canónica con `magic_engine`; los errores vuelven al modelo, hasta 3 veces.
- Modelo configurable, Sonnet por defecto, con `claude -p` o el Agent SDK.
- Cuarentena: si hace falta un bloque nuevo, la carta sale con una propuesta de bloque en vez de inventarlo.
- Borrar `traduccion/`.

**Ficheros.** `translator/`; se borra `traduccion/`.

**Hecho cuando.** `python -m translator "Flame Lash"` devuelve una carta v2 válida y canónica.

**Depende de.** F7-1, F3-16.

- [ ] Terminado

### F7-3 · Conjunto de oro y evaluación

**Objetivo.** Saber cuánto acierta el traductor y con qué modelo.

**Contexto.** Las 39 cartas de F3-2 son la respuesta correcta.

**Qué hacer.**

- Traducir las 39 cartas y medir cuatro cifras: JSON válido, igual a la carta de oro tras canonicalizar, mismo comportamiento (mismos eventos en los escenarios con la de oro y con la traducida) y bloques inventados que ya existían.
- Repetirlo con Sonnet y con Haiku, y medir el coste por carta.

**Ficheros.** `translator/evaluate.py`, resultados en `runs/`.

**Hecho cuando.** Hay una tabla con las cuatro cifras y el coste por modelo, y una decisión de qué modelo usar.

**Depende de.** F7-2.

- [ ] Terminado

### F7-4 · Ejemplos parecidos y decisiones

**Objetivo.** Que el traductor reutilice bloques en vez de inventarlos.

**Contexto.** Pipeline, etapa 1, paso 2. Ver cómo se escribió algo parecido es lo que más empuja a reutilizar.

**Qué hacer.**

- Buscar las cartas ya traducidas más parecidas por palabras clave y frases del Oracle, y pasarlas como ejemplos.
- Añadir las decisiones de `decisions.md` como ejemplos.

**Ficheros.** `translator/examples.py`, `decisions.md`.

**Hecho cuando.** Repetir F7-3 con ejemplos baja el número de bloques inventados.

**Depende de.** F7-3.

- [ ] Terminado

### F7-5 · JSON-LD y OWL generados desde el registro

**Objetivo.** Que las cartas sean también un grafo consultable y que el vocabulario tenga su ontología, sin editarla a mano.

**Contexto.** Esquema v2, «Guía: JSON-LD y OWL paso a paso». Sustituye a `IA_OWL/` e `IA_JSON/`. Ahora la fuente es el registro de Rust.

**Qué hacer.**

- Elegir el espacio de nombres (por ejemplo `https://dipromm.github.io/magic/vocab#`).
- `engine-cli vocab` genera `context.jsonld` y `vocab.ttl` desde el registro y las bibliotecas.
- Añadir `@context` y `@id` a cada carta.
- Un test que cargue las cartas con `rdflib` y compruebe que todos los identificadores están en la ontología, y una consulta SPARQL de ejemplo.

**Ficheros.** `crates/engine-cli/src/vocab.rs`, `docs/vocab/`; se borran `IA_OWL/` e `IA_JSON/`.

**Hecho cuando.** El test pasa, `vocab.ttl` abre en Protégé y la consulta de ejemplo devuelve las cartas que crean fichas.

**Depende de.** F3-15.

- [ ] Terminado

### F7-6 · Medir la curva de bloques

**Objetivo.** La prueba de tu tesis por el lado de la programación: cada carta nueva necesita cada vez menos bloques nuevos.

**Contexto.** En el starter ya se ve: 2,06 bloques nuevos por carta en las 10 primeras y 0,49 en las 10 últimas. Falta medirlo en un set completo.

**Qué hacer.**

- Traducir el set completo de Bloomburrow sin implementar nada.
- Calcular la curva de bloques distintos frente a cartas cubiertas, con muchos órdenes aleatorios y con el orden voraz de las olas.
- Guardar el gráfico y los datos.

**Ficheros.** `scripts/block_curve.py`, `docs/figures/`.

**Hecho cuando.** Hay un gráfico de la curva con sus datos, listo para el README.

**Depende de.** F7-4.

- [ ] Terminado

## F8 · Pipeline de agentes

Monta el pipeline sobre las piezas `[pipeline]` de las fases anteriores, ahora programando bloques en Rust. El diseño está en el documento del pipeline: tres etapas, dos revisiones tuyas, Sonnet para decidir y programar, Haiku para pasos sencillos y Opus como escalado. Criterio de fase: el primer bloque nuevo fusionado a través del pipeline.

### F8-1 · Orquestador

**Objetivo.** Un script de Python que ejecute los pasos del pipeline, llame a cada agente y guarde el estado.

**Contexto.** Pipeline, «Decisiones»: script propio que llama a `claude -p` o al Agent SDK con tu suscripción, sin LangGraph, ADK ni n8n.

**Qué hacer.**

- Configuración por rol: modelo, herramientas permitidas, JSON Schema de salida y ruta donde puede escribir.
- Estado de cada ejecución en `runs/<fecha>/`, para reanudar si algo se corta.
- Presupuesto por bloque y por ola, con el coste de cada llamada anotado.
- Escalado a Opus cuando un paso agota sus intentos.

**Ficheros.** `pipeline/`.

**Hecho cuando.** `python -m pipeline run --dry-run` recorre las tres etapas con agentes simulados y deja el registro en `runs/`.

**Depende de.** F3-16, F3-15.

- [ ] Terminado

### F8-2 · Etapa 1: traducir

**Objetivo.** Traducir un lote con dos traductores, comparar y dejar listo lo que necesita tu revisión.

**Contexto.** Pipeline, «Etapa 1 · Traducir». Traductor B: Sonnet con otro método (primero describe la carta en bloques con frases y después escribe el JSON).

**Qué hacer.**

- Datos y ejemplos parecidos (F7-1 y F7-4), traductores A y B (F7-2), comparar con el diff de F2-5, reconciliar si difieren y el agente «¿se compone?» para cada bloque nuevo propuesto.
- Para la revisión de vocabulario: cartas reconciliadas, bloques nuevos y una muestra del 10 % de las aceptadas.

**Ficheros.** `pipeline/stage_translate.py`, `pipeline/prompts/`.

**Hecho cuando.** Un lote de 10 cartas sale con su estado y con la lista de lo que hay que revisar.

**Depende de.** F8-1, F7-4.

- [ ] Terminado

### F8-3 · Página de revisión

**Objetivo.** Revisar rápido lo que deja el pipeline, con un botón para aceptarlo todo.

**Contexto.** Pipeline, «Decisiones»: dos revisiones en una página web local, con la identidad visual del proyecto.

**Qué hacer.**

- Página web con los componentes de F10-1, servida por un servidor local de Python.
- Revisión de vocabulario: una tarjeta por carta reconciliada o bloque nuevo, con el resumen de Haiku y el diff plegado.
- Revisión de ola: una tarjeta por bloque con resumen, escenarios, diff, resultado de las puertas y una repetición corta.
- «Aceptar todo» y devolver con comentario. Cada decisión se anota en `decisions.md`.
- Comprobada con la skill `ui-verify`.

**Ficheros.** `pipeline/review/`.

**Hecho cuando.** Se revisa el lote de F8-2 entero en la página y se acepta con un clic.

**Depende de.** F8-2, F10-1.

- [ ] Terminado

### F8-4 · Etapa 2: planificar

**Objetivo.** Convertir los bloques pendientes en olas con sus specs revisadas.

**Contexto.** Pipeline, «Etapa 2 · Planificar»: tamaños S, M y L (los L son tickets para ti), olas de 5 bloques y revisión de specs por el agente revisor.

**Qué hacer.**

- Cobertura y tamaños con F3-15.
- Olas elegidas de forma voraz por cartas desbloqueadas y esfuerzo.
- Specs con la plantilla de F3-16, revisadas contra el reglamento.
- Una issue por bloque.

**Ficheros.** `pipeline/stage_plan.py`.

**Hecho cuando.** Con los bloques que dejó F8-2 sale una ola con 5 specs revisadas y sus issues.

**Depende de.** F8-3.

- [ ] Terminado

### F8-5 · Etapa 3: construir

**Objetivo.** Implementar en Rust cada bloque de una ola, con sus escenarios y sus puertas automáticas.

**Contexto.** Pipeline, «Etapa 3 · Construir» y «Guardias». El compilador de Rust es una puerta más, antes que los tests.

**Qué hacer.**

- Esqueleto, autor de escenarios y examen (los escenarios tienen que fallar con el bloque vacío).
- Revisión de spec frente a escenarios y sello con hash.
- Programador de caja negra con 3 intentos, en su propio worktree, tocando solo `crates/engine/src/blocks/<block>.rs`.
- Puertas: `cargo build`, `cargo clippy`, escenarios, toda la batería, fuzz, determinismo y benchmark.
- Revisor con contexto limpio y 2 rechazos como máximo.
- Entrega: el registro y la cobertura se actualizan.

**Ficheros.** `pipeline/stage_build.py`.

**Hecho cuando.** Un bloque de la ola de F8-4 llega a la revisión de ola con todas las puertas en verde.

**Depende de.** F8-4.

- [ ] Terminado

### F8-6 · Primera ola real

**Objetivo.** Pasar un lote real por el pipeline completo y medir lo que cuesta.

**Contexto.** Unas 50 cartas de Bloomburrow fuera del starter.

**Qué hacer.**

- Ejecutar las tres etapas sobre el lote.
- Medir coste por carta y por bloque, tiempo por bloque, intentos, rechazos y cuánto tiempo te llevan las dos revisiones.
- Ajustar modelos, límites y prompts con esas cifras.

**Ficheros.** Resultados en `runs/` y un resumen en `docs/pipeline-report.md`.

**Hecho cuando.** Al menos un bloque nuevo está fusionado a través del pipeline, las cartas que lo usan pasan a soportadas y hay un informe con las cifras.

**Depende de.** F8-5.

- [ ] Terminado

## F9 · Commander a cuatro

El formato completo de Commander en el motor, y RL a cuatro jugadores. Es la parte de investigación: no hay una receta probada para Magic en todos contra todos. Criterio de fase: más del 25 % de victorias (el azar) contra tres `heuristic-v1`, con intervalo del 95 %.

### F9-1 · Reglas de Commander

**Objetivo.** Jugar Commander con todas sus reglas.

**Contexto.** Regla 903 del reglamento. El motor ya es para N jugadores desde F3, así que esto se suma sin reescribir el combate ni la prioridad.

**Qué hacer.**

- Zona de mando, lanzar el comandante desde ella, impuesto de comandante y la opción de devolverlo a la zona de mando.
- 40 vidas, 21 de daño de combate de un mismo comandante e identidad de color.
- Validación de mazo: 100 cartas, un ejemplar de cada salvo tierras básicas.
- Escenarios para cada regla nueva.

**Ficheros.** `crates/engine/src/formats/commander.rs`, `scenarios/commander/`.

**Hecho cuando.** Los escenarios de Commander están en verde, y el fuzz a 4 jugadores en formato Commander pasa 100 000 partidas sin violaciones.

**Depende de.** F5-5.

- [ ] Terminado

### F9-2 · Mazos de Commander soportados

**Objetivo.** Al menos cuatro mazos de Commander con todas sus cartas soportadas.

**Contexto.** Solo se juega con cartas soportadas. Hacen falta muchas más que las de Bloomburrow, así que esto depende de que el pipeline haya avanzado.

**Qué hacer.**

- Elegir cuatro mazos (precons o listas públicas) y pasar sus cartas por el pipeline.
- Ver con F3-15 qué falta y ordenar las olas para cerrarlos.

**Ficheros.** `decks/commander/`.

**Hecho cuando.** Los cuatro mazos cargan sin cartas rechazadas.

**Depende de.** F9-1, F8-6.

- [ ] Terminado

### F9-3 · RL a cuatro asientos

**Objetivo.** Entrenar una política que juegue Commander a cuatro.

**Contexto.** Con cuatro jugadores el juego deja de ser de suma cero. La red de entidades admite cualquier número de rivales sin cambiar su forma.

**Qué hacer.**

- Una sola política en los cuatro asientos, con recompensa +1 al ganador y −1/3 a cada perdedor.
- Recolección distribuida de F5-2, con partidas de 4.
- Las métricas de F4-4, añadiendo la posición final de cada asiento.

**Ficheros.** `configs/commander.yaml`, `rl/`.

**Hecho cuando.** Un entreno corto mejora su winrate contra tres `heuristic-v1` a lo largo del entreno.

**Depende de.** F9-2.

- [ ] Terminado

### F9-4 · Evaluación y análisis a cuatro

**Objetivo.** Saber si la política a cuatro funciona y por qué.

**Contexto.** En partidas a cuatro hay mucha varianza: hacen falta muchas partidas y semillas emparejadas.

**Qué hacer.**

- Evaluar contra tres `heuristic-v1`, rotando asientos y mazos, con intervalos.
- Analizar patrones: a quién ataca, cuándo se alinea contra el líder y cómo gestiona el daño de comandante.

**Ficheros.** `docs/models/`, `runs/`.

**Hecho cuando.** Hay una tabla con el winrate frente al 25 % del azar, con intervalo, y un breve análisis de comportamiento.

**Depende de.** F9-3.

- [ ] Terminado

## F10 · Presentación

Lo que se ve del proyecto: una identidad visual, una mesa web sobre el mismo motor para jugar y ver partidas y un README con resultados reproducibles. F10-1 se puede hacer en cualquier momento después de F0, y la necesita F8-3. Criterio de fase: todo se reproduce con un comando y la demo está publicada.

### F10-1 · Identidad visual

**Objetivo.** Un estilo común para la mesa web, la página de revisión y el README.

**Contexto.** Te importa mucho la interfaz para presentar el proyecto. Pipeline, «Para la interfaz y la presentación».

**Qué hacer.**

- Colores a partir de los cinco de maná, tipografía, espaciados y componentes básicos (tarjeta de carta, panel, botón, etiqueta de estado).
- Exportarlo como variables CSS y una pequeña librería de componentes que comparten la mesa y la página de revisión.
- Skill `frontend-design` para la dirección visual, y crear la skill `ui-verify` con Playwright.

**Ficheros.** `ui/theme/`, `.claude/skills/ui-verify/`, `ui/components/`.

**Hecho cuando.** Hay una página de muestra con todos los componentes, revisada con capturas de `ui-verify`.

**Depende de.** F0.

- [ ] Terminado

### F10-2 · Mesa web: jugar y ver partidas

**Objetivo.** Una sola aplicación web para jugar contra la IA, de 2 a 4 jugadores, y para reproducir cualquier partida grabada viendo lo que pensaba el agente en cada decisión.

**Contexto.** Sustituye a la mesa de Godot y al visor separado. El motor compilado a WebAssembly y la política exportada a ONNX corren en el navegador, así que no hace falta servidor ni Python. Hoy `mesa.gd` (1 095 líneas) habla con `mesa_api.py` por HTTP, y `torch.load(..., weights_only=False)` ejecuta código de un `.pth` ajeno: todo eso desaparece.

**Qué hacer.**

- Un crate `engine-wasm` que expone la partida al navegador.
- Exportar la política a ONNX y ejecutarla con onnxruntime-web.
- Modo jugar: mano, campo, pila, panel de acciones, y elección de objetivos y pagos. Los eventos de la IA se animan uno a uno.
- Modo ver: reproducir una grabación de F3-13 turno a turno, con las acciones legales, su probabilidad y el valor del crítico; avanzar, retroceder y saltar a un turno.
- Mesa para 2 y para 4 jugadores, con los componentes de F10-1. Imágenes de cartas desde Scryfall con caché, nunca en el repo.
- Comprobada con `ui-verify`. Al terminar, borrar `mesa/` y `mesa_api.py`.

**Ficheros.** `crates/engine-wasm/`, `ui/app/`, `rl/export_onnx.py`; se borran `mesa/` y `motor_prueba/mesa_api.py`.

**Hecho cuando.** En el navegador, sin Python, se juega una partida entera contra el checkpoint de F5-5 viendo cada acción de la IA, y una partida grabada se reproduce con el mismo resumen final que en el motor nativo.

**Depende de.** F10-1, F3-13, F5-5.

- [ ] Terminado

### F10-3 · README y `make eval`

**Objetivo.** Que cualquiera reproduzca los resultados con un comando y entienda el proyecto en dos minutos.

**Contexto.** Hoy el README tiene cifras de la época del motor 124/50.

**Qué hacer.**

- `make eval`: evalúa el checkpoint publicado contra los rivales con versión y regenera las tablas.
- README nuevo: qué es; la tesis de los bloques con la curva de F7-6 y la generalización de F5-6; la arquitectura con un diagrama; los resultados con fecha y commit; enlaces a la mesa web y al vocabulario; y trabajo relacionado (manabot, phase.rs, Ironsmith, Ataraxos).
- Las cifras viejas pasan a `docs/history.md`.

**Ficheros.** `README.md`, `Makefile`, `docs/`.

**Hecho cuando.** En un entorno limpio, `make eval` reproduce las cifras del README.

**Depende de.** F5-7, F7-6.

- [ ] Terminado

### F10-4 · Publicar

**Objetivo.** Una demo pública para enlazar en el CV.

**Contexto.** El repo no tiene licencia, y hay que decidirla antes de publicar. Los scripts de Forge no se incluyen nunca, porque son GPL-3.

**Qué hacer.**

- Elegir y añadir una licencia.
- Publicar con GitHub Pages la mesa web (jugar contra la IA y varias partidas de ejemplo), el vocabulario (`context.jsonld` y `vocab.ttl`) y la curva de bloques.

**Ficheros.** `LICENSE`, `docs/`, `.github/workflows/pages.yml`.

**Hecho cuando.** La demo se abre desde una URL pública y se puede jugar en ella, y el espacio de nombres del vocabulario resuelve.

**Depende de.** F10-2, F10-3, F7-5.

- [ ] Terminado
