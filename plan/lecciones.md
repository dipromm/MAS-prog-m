# Lecciones de fases anteriores

Lo que costó intentos o rondas en cada fase. El planner lo lee siempre: evita repetirlo.

## F1 (2026-12-08)
- F1-1 (2 rondas, 1 intento): `.claude/settings.json` quedó ignorado por .gitignore y no entró en el commit; tras crear un fichero nuevo, comprueba con `git status --ignored`.
- F1-2 (3 rondas): `*.json` del .gitignore dejó fuera `spec/events.schema.json` y la CI no lo vio; añade la excepción `!ruta` en el mismo paso que crea el fichero.
- F1-2: la prueba de cobertura se escribió a mano y omitía métodos que cambian estado; deriva la lista del código (introspección) en vez de copiarla.
- F1-1: la herramienta ya existente (mtg-rules) se sustituyó por una propia sin que la ficha lo pidiera; si la ficha manda usar algo, úsalo o pregunta antes de reemplazarlo.
- F1-1: una pregunta con `problema` de más de una frase se devolvió al agente; el `problema` es una sola frase sin jerga.
- F1-1: el primer intento falló en `mas-check` por ficheros que el repo no tenía; si una puerta pide algo que no existe, dilo en `questions.md` en vez de dejarlo sin hacer.
- F1-4: un escenario con una sola ronda de `pass_priority` no llegaba al evento esperado (pasa de Upkeep a Draw); comprueba cada escenario contra el motor antes de darlo por bueno.
- F1-3 y F1-5 salieron a la primera: fichas con criterio medible y ficheros acotados no costaron rondas.

## F2 (2026-12-09)
- F2-2 (reabierto 3 veces): el planner tocó el repo y el paso se bloqueó; el planner escribe solo en `runs/<paso>/` (plan.md, questions.md), nunca en el repo.
- F2-2: `pip-audit` re-resolvía pyproject y chocaba con `jsonschema`; ahora audita el entorno instalado del objetivo con línea base por fase (M10e).
- F2-2: reabrir por una versión concreta (pyo3 0.29, RUSTSEC-2026-0176/0177) costó otra planificación; deja la versión mínima segura en la ficha si se conoce.
- F2-3: el plan puso `gh run list` en Comprobación; las comprobaciones corren antes de cualquier push y la CI solo se mira en el PR de fase. Comprobación: solo comandos locales y sin red.
- F2-4 (3 intentos y un bloqueo): `git diff --exit-code schema/card.schema.json` falla siempre porque las puertas corren antes del commit; usa un test que regenere y compare con el árbol de trabajo.
- F2-4: una línea de `## Decisiones tomadas` de 121 caracteres (máximo 120) gastó un intento; acórtalas antes de escribir el plan.
- F2-4: el documento de diseño (plan/esquema-cartas-v2.md) tuvo que pasarse con /revisar tras 7 min de espera; cita en la ficha las secciones que el planner debe leer.
- F2-5 (1 ronda, 1 intento): `crates/engine/tests/variants/*.json` quedó ignorado por .gitignore (puerta de ignorados); y faltaba un test de condiciones fuera de sitio que cubriera la ficha.
- F2-0, F2-2 y F2-3 acabaron en la primera pasada de revisión; los fallos caros fueron de proceso (Comprobación, ignorados, reaperturas), no de código.
