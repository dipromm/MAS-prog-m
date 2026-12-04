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
- `/skip` da el paso por hecho (los que dependen de él empiezan); `/retry` reencola los bloqueados; `/resume` solo quita la pausa.

