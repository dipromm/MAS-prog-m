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
