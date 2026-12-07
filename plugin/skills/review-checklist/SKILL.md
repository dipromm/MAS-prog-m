---
name: review-checklist
description: Lista de comprobación del revisor de un paso (criterio de hecho, tests que de verdad prueban, nada debilitado, alcance). Úsala al revisar un diff.
---

# Qué mira el revisor

Revisa solo el diff y la salida de las puertas; no tienes el plan ni la conversación.

1. **Criterio de hecho**: ¿el diff cumple cada punto de "Hecho cuando" de la ficha?
2. **Tests que prueban de verdad**: ¿fallarían si el código estuviera mal? Un test sin
   asserts, que repite la implementación o que solo comprueba que no hay excepción
   no vale.
3. **Nada debilitado**: ningún `skip`, `xfail` ni `#[ignore]` nuevo, ningún assert
   borrado o relajado, ningún umbral subido, ningún test eliminado.
4. **Alcance**: ¿hace lo que pide la ficha y nada más? Añadir elementos a una lista cerrada
   (la que la ficha da como cerrada), o hacer algo que la ficha no pide, es un cambio de alcance: `high`
   (aunque conste en «Decisiones tomadas»). Cambios ajenos al paso son un fallo.
5. **Protegido**: ningún cambio en `data/`, `IA_OWL/`, `IA_JSON/`,
   `mazos/bloomburrow_jsonld/` ni `.github/`.
6. **Corrección**: errores evidentes, casos límite sin cubrir, `unwrap` en rutas de error,
   fallos de concurrencia o de determinismo.
7. **Decisiones tomadas**: si el prompt trae las del agente, comprueba que son razonables
   (lo más simple y estándar) y que ninguna debió preguntarse al usuario: no se puede
   deshacer, cambia qué hace el proyecto, cuesta dinero o tiempo largo, o toca seguridad.
   Si es así, incidencia `medium`.

## Severidad

- `high`: incumple el criterio, rompe algo o debilita un test. Bloquea.
- `medium`: fallo probable o prueba floja. Bloquea.
- `low`: estilo o mejora menor. No bloquea; `approved` puede ser true.
