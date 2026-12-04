# Proyecto magic: plan de máximo rendimiento (Rust)

Dec 4, 2026 · @Mario Merino Martin

## Resumen

El núcleo v2 se escribe directamente en Rust, sin pasar antes por Python. Python se queda para lo que hace bien: entrenar con PyTorch, el traductor y el pipeline de agentes. El mismo motor en Rust sirve para entrenar (PyO3) y, compilado a WebAssembly, para una mesa web donde se juega contra la IA y se ven partidas.

- **Por qué.** En autojuego, la fuerza sale de cuántas partidas juegas. Medido el 4/12, managym da 25 488 decisiones por segundo en un hilo y tu motor da 74 pasos por segundo con la observación incluida. Sin la observación, la diferencia sigue siendo de unas 75 veces.
- **Algoritmo.** Autojuego amortiguado (la receta de Ataraxos, que también usa manabot), con recompensa solo por ganar o perder y los dos asientos aprendiendo. La red trabaja sobre entidades y lee cada carta a través de sus bloques. Encima, búsqueda durante la partida.
- **Lo que no cambia.** Las cartas siguen siendo datos JSON compuestos de bloques, y siguen el pipeline de agentes, la ontología y Commander. Justo eso es lo que manabot deja fuera de su alcance, así que es lo que te diferencia.
- **El plan.** F0 está hecho. F1 pasa a ser una especificación ejecutable, independiente del lenguaje. Los arreglos al motor de Python desaparecen, y las fases se reordenan como explica «Nuevo orden de fases».

## Lo que dicen los datos

El cuello de botella es el motor, no la red: en manabot, jugar partidas se lleva el 82,5 % del tiempo de entreno.

| Medida | managym / manabot | magic hoy |
| --- | --- | --- |
| Velocidad del motor, un hilo, partidas aleatorias | 25 488 decisiones/s (149 partidas/s) | 74 pasos/s con observación; unos 330 sin ella |
| Mayor entreno | 331,2 M decisiones en una GPU L4, con tope de 50 $ | Entrenos cortos que colapsan a «tierra y pasar» |
| Resultado | De 0,065 a 0,801 contra su heurístico; Elo de 525 a 1 248 | Sin medir contra rivales fijos |
| Cartas | 443 admitidas; entrena con el set de Avatar | 39 del starter |
| Tamaño del motor | Unas 360 000 líneas de Rust | Unas 3 600 líneas de Python en `reglas/` |

La velocidad la medí yo el 4/12, instalando `managym` 0.3.1 en un entorno aislado y con sus mazos de ejemplo. El resto sale de su repositorio.

Lo que aprendieron y nos sirve:

- **Recompensa.** El shaping por potencial no mejoró a la recompensa de solo ganar o perder, y el shaping que paga por cada evento perdió unos 14 puntos ([exp-04](https://github.com/loopflowstudio/manabot/blob/main/experiments/reports/exp-04-potential-shaping.md)).
- **Asientos.** Aprender desde los dos asientos llegó a la misma puntuación unas 1,4 veces antes.
- **Tamaño de la red.** La red más pequeña (ancho 64 y dos capas de atención, unos 200 000 parámetros) aguantó. Las grandes no mejoraron en ese horizonte.
- **Batching.** El mismo entreno pasó de unos 110 minutos con 4 partidas en paralelo a unos 5 con 256.
- **Búsqueda.** La búsqueda espejo con manos rivales muestreadas suma entre 12,5 y 17,4 puntos sobre la política sola. PUCT con 1 024 simulaciones solo sumó 4,5 y costó más ([search-mirror](https://github.com/loopflowstudio/manabot/blob/main/experiments/reports/search-mirror.md)).
- **LLM como rival.** Claude Haiku 5.5, con razonamiento alto, ganó 51 de 100 partidas a su mejor política, a 0,37 $ por partida ([informe](https://github.com/loopflowstudio/manabot/blob/main/experiments/reports/haiku-mtg183.md)).
- **Rivales de referencia.** Al reescribir su heurístico, pasó de ganar el 18 % al 62 % de las partidas contra el mismo checkpoint. Cada Elo va atado a una versión fija del rival.

El estado del arte en juegos de información oculta es **Ataraxos** (Nature, 30/9/2026). Ganó 15-1 con 4 tablas al jugador de Stratego más laureado, y con la misma receta superó los récords en Hanabi y Dou Dizhu. Entrenó una semana en 16 H100. Combina tres piezas: una red de política y valor entrenada con autojuego amortiguado, una red de creencias sobre lo oculto y búsqueda durante la partida ([artículo](https://arxiv.org/pdf/2511.07312), [resumen](https://aiweekly.co/alerts/ataraxos-beats-top-stratego-player-trained-for-under-8000)).

## Qué copiar de manabot y qué no

Copiamos sus ideas, pero no su código ni su forma de escribir cartas. No conviene hacer un fork: son 360 000 líneas que no podrías entender a fondo, y dejan fuera a propósito justo lo que tú quieres. Según su README, no son objetivos suyos: leer el texto de las cartas o dar a un LLM autoridad sobre la legalidad, el multijugador ni la amplitud de Commander. Su licencia es MIT, así que podemos tomar ideas y piezas concretas citándolas.

| Pieza | Qué tomamos | Cómo queda en magic |
| --- | --- | --- |
| Motor | Rust con PyO3, determinista por semilla; las decisiones con una sola opción las juega el motor | Igual |
| Ofrecer, pagar y ejecutar | Una sola autoridad: lo que se ofrece siempre se puede completar | Arregla de raíz el fallo R3 del pago de maná |
| Cartas | La confirmación de tu tesis: un efecto es un verbo sobre un selector, y una mecánica nueva es una variante nueva con su test, nunca un caso especial | Ellos escriben una función de Rust por carta. Nosotros guardamos la carta como JSON sobre bloques en Rust, así que se puede traducir, validar y publicar como grafo sin compilar |
| Observación | Lo que ve cada asiento, con entidades, y acciones que apuntan a objetos | Es el F4-1 que ya teníamos, construido dentro del motor |
| Codificador de carta | Leer lo que hace la carta, no solo su nombre (ellos usan una GRU sobre tokens de reglas) | Leer la carta como secuencia de bloques, sacada directamente de su JSON |
| Aprendizaje | Autojuego amortiguado, solo recompensa terminal, los dos asientos, valor categórico ganar/empate/perder, media móvil (EMA) de los pesos | Igual |
| Arranque | Kickstart: un maestro fijo cuya influencia baja hasta cero | El maestro puede ser el heurístico o partidas jugadas por Claude |
| Evaluación | Rivales fijos con versión, intervalos de Wilson, Elo, partidas emparejadas | Sustituye a lo que había en F2-5 |
| Búsqueda | Búsqueda espejo con manos rivales muestreadas | Fase propia, después del primer entreno largo |
| Grabación | Una fila por partida (semilla, acciones y resúmenes de estado) para reproducirla | Base del visor y de los replays de Godot |
| Principios del motor | Separar lo que se propone de lo que pasa en los reemplazos; distinguir información actual de la última conocida; testigos mínimos para cada mecánica | Van a las skills `new-block` y `mtg-rules` |

## Arquitectura

Las reglas viven en un único motor en Rust, y todo lo demás lo usa sin duplicarlas.

&#91;embedded content: arquitectura · un motor, cuatro usos\]

El pipeline traduce el Oracle a cartas JSON y, cuando falta un bloque, lo programa en Rust. El motor carga las cartas al iniciar y las convierte a sus tipos internos, así que el JSON no cuesta nada durante la partida. La fuente única del esquema pasa de Pydantic a los tipos de Rust: el JSON Schema se exporta desde ahí y los modelos de Python se generan a partir de él. La mesa web carga el motor como WebAssembly y la política como ONNX, así que funciona sin servidor ni Python. Godot y `mesa_api.py` desaparecen.

## Algoritmo y red recomendados

La mejor apuesta es la receta de Ataraxos adaptada a Magic, que es lo que ya hace manabot. Le sumamos nuestra ventaja: leer cada carta por los bloques de los que está hecha. Van por capas, ordenadas por lo que aportan:

1. **Velocidad.** Motor en Rust con entornos vectorizados en hilos, unas 256 partidas en paralelo por proceso. La observación se escribe directamente en buffers de NumPy, sin pasar por diccionarios de Python.
2. **Aprendizaje: autojuego amortiguado.** Recorte de PPO a 0,2, más una penalización KL hacia la política que jugó el lote y otra hacia un «imán» uniforme por tipo de acción, cuyo peso va bajando. Se entrena solo con el 25 % de decisiones de mayor ventaja absoluta. El valor es categórico (ganar, empatar o perder) y se guarda una media móvil (EMA) de los pesos. La recompensa es ±1 al final y nada más, y aprenden los dos asientos, cada uno con su propia trayectoria.
3. **Red de entidades.** Un transformer pequeño, de ancho 64 y dos capas de atención para empezar; solo se agranda si las cifras lo piden. Cada carta entra como su secuencia de bloques, cada acción se puntúa con los objetos a los que apunta, y una cabeza aparte da el valor.
4. **Arranque con maestro (opcional).** Kickstart desde un maestro que se desvanece: el heurístico o una política clonada de partidas jugadas por Claude. Ahorra la fase de colapso del principio. Cada partida de Claude cuesta unos 0,37 $ por API; con la suscripción hay que medir si los límites dan para ello.
5. **Búsqueda durante la partida.** Búsqueda espejo: desde cada jugada candidata, la política juega hasta el final en varias copias de la partida con la mano rival muestreada. En manabot sumó entre 12,5 y 17,4 puntos.
6. **Red de creencias.** La tercera pieza de Ataraxos: estima la mano y la biblioteca del rival para muestrear mejor en la búsqueda. En manabot todavía no ha dado fuerza, así que va al final, como investigación.
7. **Generalización (el experimento propio).** Entrenar con un subconjunto de cartas y medir con mazos que llevan cartas no vistas, hechas de bloques conocidos. Si funciona, demuestra la tesis por el lado del RL, no solo por el de la programación.

Se queda fuera el shaping por defecto. Se puede medir una vez como experimento, pero la evidencia de manabot dice que no aporta.

## Commander a cuatro

El motor nace para N jugadores. El RL empieza en 1 contra 1 y pasa a cuatro después.

- **Motor.** Desde el principio: orden de turnos y prioridad para N jugadores, cada atacante elige a quién ataca, y las reglas de cuando un jugador abandona la partida (sección 800 del reglamento). Lo propio de Commander va después, como fase propia (regla 903): zona de mando, impuesto de comandante, 21 de daño de comandante, 40 vidas e identidad de color. Meterlo tarde en un motor pensado para dos jugadores obliga a reescribir el combate y la prioridad. Al revés cuesta poco.
- **Observación y red.** La red de entidades admite cualquier número de rivales sin cambiar su forma. Cada rival es un jugador más, con sus objetos.
- **Aprendizaje.** Con dos jugadores, el juego es de suma cero y la teoría del autojuego está clara. Con cuatro en todos contra todos deja de serlo, y no hay una receta probada en Magic. Lo razonable es una sola política en los cuatro asientos, recompensa +1 al ganador y −1/3 a cada perdedor, y medir contra tres rivales fijos (el azar da un 25 %). Es investigación de verdad: el resultado no está garantizado, pero si sale es lo más original del proyecto.
- **Mesa.** La mesa web se diseña para cuatro desde el principio, aunque las primeras demos sean a dos.

## Hardware

No compres nada hasta que el motor en Rust esté terminado (fin de F3). Y cuando compres, el dinero va antes a la CPU que a la GPU.

- **Por qué la CPU.** Jugar partidas es más del 80 % del entreno, y la búsqueda también tira de CPU. La red es pequeña, entre 0,2 y 2 millones de parámetros, y cabe en cualquier GPU actual.
- **Primeros entrenos serios: alquilar.** Una GPU L4 en la nube por horas. El entreno más grande de manabot se hizo con un tope de 50 $, y así sabes qué te limita antes de gastar.
- **Si luego compras.** Una CPU de 16 núcleos o más, 64 GB de RAM y una GPU de gama media con 12 a 16 GB. La pondría en marcha con el primer entreno largo (F5) y no antes.
- **Escala Ataraxos.** 16 H100 durante una semana, unos miles de dólares. Solo tendría sentido para una carrera final, con la receta ya probada a pequeña escala.

Pregunta abierta: qué CPU, GPU y RAM tienes ahora en el PC «diprom».

## Nuevo orden de fases

Pasamos de 8 fases a 11: el núcleo en Rust va antes que todo lo demás, y entran tres fases nuevas (base de Rust, búsqueda y Commander).

&#91;embedded content: nuevo orden · 11 fases, tres pistas tras F3\]

La identidad visual de F10 se puede hacer en cualquier momento, y la página de revisión de F8 la necesita. La antigua F2 (arreglar el reparto de recompensa en Tianshou) desaparece: el diagnóstico sigue en el análisis, pero el entrenador nuevo la sustituye.

| Fase | Pasos | Qué cambia frente al plan anterior |
| --- | --- | --- |
| F1 · Especificación ejecutable | Vocabulario de eventos; formato YAML de escenarios con su JSON Schema; escenarios de R1–R5 y de cada palabra clave del starter; invariantes del fuzz; guardarraíles de Claude Code y skill de reglas | Ya no se arregla nada en el motor de Python: los escenarios se escriben para el motor de Rust |
| F2 · Base de Rust | Aprender Rust con un bloque de juguete; workspace de cargo (motor, bindings, CLI) y maturin; CI en Linux y Windows; tipos del esquema v2 con serde y JSON Schema exportado; forma canónica, diff y validador | Lo que eran F3-1 y F3-2 en Pydantic pasa a Rust |
| F3 · Núcleo v2 en Rust | Bibliotecas; migrar las 39 cartas; registro de bloques; estado y eventos; intérprete con referencias y condiciones; capas y reemplazos; puntos de regla y combate; N jugadores; ejecutor de escenarios, fuzz y determinismo; observación, entornos vectorizados y benchmark; grabación; borrar `reglas/` | Sustituye a la F1 y la F3 antiguas. El benchmark exige 25 000 decisiones/s |
| F4 · Entrenador | Test de la señal; autojuego amortiguado; red de entidades que lee bloques; métricas; rivales con versión (aleatorio, pasar, heurístico en Rust); evaluación con Wilson y Elo; entreno corto | Sustituye a la F2 antigua y a F4-1 y F4-2. Sin Tianshou |
| F5 · Entreno serio | Entreno largo en GPU alquilada; kickstart opcional; Claude Haiku como rival de referencia; experimento de generalización; ficha del modelo | Sale el shaping; entran Claude y la generalización |
| F6 · Búsqueda y creencias | Búsqueda espejo; red de creencias | Nueva |
| F7 · Traductor | Datos de Scryfall; traductor que valida con el motor; conjunto de oro; ejemplos parecidos; JSON-LD y OWL generados desde el registro de Rust; curva de bloques | Es la F5 antigua. Puede ir en paralelo con F4 a F6 |
| F8 · Pipeline de agentes | Orquestador; traducir; página de revisión; planificar; construir; primera ola | Es la F6 antigua. El programador escribe bloques en Rust, y las puertas son cargo test, clippy, escenarios, fuzz y benchmark |
| F9 · Commander a cuatro | Reglas de la 903; RL a cuatro asientos; evaluación contra tres rivales | Nueva |
| F10 · Presentación | Identidad visual; mesa web para jugar y ver partidas (WASM y ONNX); README y `make eval`; publicar | Godot se sustituye por una mesa web: un enlace público, la misma tecnología que la página de revisión y pruebas automáticas con Playwright |

Si das el visto bueno, reescribo el timeline paso a paso con este orden y el mismo formato de antes.

## Riesgos y objetivos medibles

Los objetivos son ambiciosos a propósito, pero cada uno se puede medir con un comando.

| Objetivo | Cifra | Se mide en |
| --- | --- | --- |
| Velocidad del motor | 25 000 decisiones/s o más por hilo, con observación, y escala casi lineal con los hilos | F3 (benchmark) |
| Corrección | Todos los escenarios en verde y 1 millón de partidas de fuzz sin violaciones | F3 |
| Fuerza en 1 contra 1 | 0,80 o más contra el heurístico v1 en las 4 combinaciones de asiento y mazo | F5 |
| Fuerza frente a un LLM | Más del 50 % contra Claude Haiku 5.5 con razonamiento alto, con búsqueda e intervalo del 95 % | F6 |
| Generalización | Con cartas no vistas hechas de bloques conocidos, perder menos de 10 puntos frente a las vistas | F5 |
| Tesis de los bloques | La curva de bloques nuevos por carta, medida en un set completo | F7 |
| Commander | Más del 25 % (el azar) contra tres heurísticos, con intervalo | F9 |

Riesgos:

- **Aprender Rust.** Es la curva más dura. Lo mitiga un primer paso con un bloque pequeño antes de tocar el motor, Claude Code escribiendo y tú revisando, y el compilador, que caza muchos fallos antes de los tests.
- **Tamaño del trabajo.** A manabot le ha llevado desde marzo de 2026 llegar a 443 cartas. Por eso el alcance de F3 se limita al starter, y el resto lo traen el traductor y el pipeline.
- **Dos motores a la vez.** Durante la migración, el motor de Python queda congelado como referencia: no se arregla ni se amplía. Se borra al final de F3.
- **Windows.** Rust y maturin necesitan las Build Tools de Visual Studio. La CI compila también en Windows desde el primer día.
- **Commander con RL.** Puede no converger. Es la parte de investigación, y va después de tener resultados en 1 contra 1.
- **Coste de Claude.** Las partidas contra Claude y el pipeline cuestan dinero o cupo de la suscripción. Hay un presupuesto por fase, y el coste se registra en cada llamada.

## Fuentes

- [manabot y managym](https://github.com/loopflowstudio/manabot): README, `docs/learning.md`, `managym/PRINCIPLES.md` e informes de `experiments/reports/`, leídos el 4/12 sobre el commit del 4/12.
- Medición propia de velocidad: `managym` 0.3.1 desde PyPI, entorno aislado, 10 segundos por configuración, 4/12.
- [Ataraxos: Scalable Decision Making for Games of Imperfect Information](https://arxiv.org/pdf/2511.07312) y su [cobertura](https://aiweekly.co/alerts/ataraxos-beats-top-stratego-player-trained-for-under-8000).
- [godot-rust (gdext)](https://github.com/godot-rust/gdext): bindings de Rust para Godot 4.
