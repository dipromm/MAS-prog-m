---
name: step-protocol
description: Protocolo de un paso del piloto (rama, test primero, criterio de hecho, cuándo preguntar y el formato de questions.md). Úsala al empezar a implementar un paso.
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

## Cuándo preguntar (regla única)

Solo preguntas al usuario si la decisión:

- no se puede deshacer (borrar datos o código que no esté en git, publicar algo, tocar `main`);
- cambia QUÉ hace el proyecto respecto al timeline (quitar o añadir funcionalidad, cambiar el alcance);
- cuesta dinero o tiempo largo (entrenos, más de 2 $ extra sobre el presupuesto del paso);
- afecta a seguridad, claves o licencias.

Todo lo demás lo decides tú: elige la opción más simple y estándar y apúntala en
`## Decisiones tomadas` de `plan.md` (una línea cada una). Toda pregunta lleva una opción
recomendada; sin recomendación no puedes preguntar.

Las decisiones que tomes tú se añaden a `## Decisiones tomadas` de `runs/<paso>/plan.md`.

## Formato de `runs/<paso>/questions.md`

YAML con estos campos exactos. El orquestador lo valida antes de enviarlo: si falta un campo,
si `titulo` o `problema` traen rutas, nombres de código o jerga, o si no hay `recomendada`, te
lo devuelve con el error (dos veces como máximo; después aplica tu recomendada).

```yaml
titulo: Borrar los datos antiguos        # 5 palabras como máximo
problema: Para seguir hay que borrar una carpeta de datos que no tiene copia de seguridad.
por_que_importa: Si se borra, esos datos no se pueden recuperar.
motivo_para_preguntar: no_se_deshace      # no_se_deshace | cambia_alcance | coste | seguridad
recomendada: A                            # la clave de una de las opciones
opciones:                                 # de 2 a 4
  - clave: A
    texto: Guardar una copia y borrar
    consecuencia: Se conservan los datos y el paso sigue adelante.
  - clave: B
    texto: No borrar nada
    consecuencia: El paso queda sin terminar hasta que el usuario decida.
detalles: |
  Aquí sí va el texto técnico: rutas, nombres de código, comandos. Solo se enseña con «Ver detalles».
```

`titulo` y `problema` los lee una persona sin conocimientos técnicos: lenguaje sencillo, sin
nombres de ficheros, de campos ni de funciones. `problema` es una sola frase.
