---
name: step-protocol
description: Protocolo de un paso del piloto (rama, test primero, criterio de hecho y cómo dejar questions.md en vez de adivinar). Úsala al empezar a implementar un paso.
---

# Protocolo de un paso

1. **Lee solo lo necesario**: la ficha del paso, `runs/<paso>/plan.md` y las secciones
   de `plan/ref/` que la ficha cita. No abras el timeline ni documentos enteros.
2. **No toques git.** La rama `step/<id>`, los commits y el push los hace el orquestador.
   Trabaja en la rama en la que ya estás.
3. **Test primero**: escribe el test que prueba el criterio, ejecútalo y mira que falla
   por la razón correcta. Después implementa lo mínimo para que pase.
4. **Usa `mas-test` y `mas-check`** en lugar de `cargo test` o `pytest` a pelo si existen:
   solo imprimen los fallos.
5. **Criterio de hecho**: el comando "Hecho cuando" de la ficha debe pasar. Ejecútalo
   antes de terminar. Si no puedes hacerlo pasar, di cuál falla y por qué.
6. **Alcance**: haz lo que pide la ficha y nada más. Nada de refactors ajenos.
7. **Prohibido debilitar tests**: ni `skip`, `xfail`, `#[ignore]`, ni borrar asserts, ni
   tocar rutas protegidas (`data/`, `IA_OWL/`, `IA_JSON/`, `.github/`). El diff lo comprueba.

## Si la ficha es ambigua

No adivines. Escribe `runs/<paso>/questions.md` con una pregunta y las opciones
`A:`, `B:`, `C:` (la C, "lo decido yo, pausa"), y termina sin más cambios.
