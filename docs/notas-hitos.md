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
