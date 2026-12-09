# Esquema de cartas v2: propuesta de diseño

Dec 3, 2026 · Mario Merino Martin

## Principios

La v2 conserva la idea de v1 (la carta es datos y el motor la interpreta) y cambia tres cosas: hay una sola forma correcta de escribir cada carta, las piezas se referencian por nombre y la estructura sigue la del reglamento, no la de las cartas que ya tenemos. Escala porque una carta nueva solo puede necesitar un bloque nuevo, nunca un cambio en la forma.

1. **Datos, no código.** Todo lo que hace una carta es una combinación de bloques registrados con parámetros tipados. Ninguna carta tiene código propio.
2. **La estructura del reglamento.** Hay cinco tipos de habilidad: hechizo, activada, disparada, estática y palabra clave. Las estáticas se dividen como en el reglamento: efectos continuos, de reemplazo, modificadores de coste y reglas sobre los puntos de regla del núcleo. Con eso entra cualquier carta futura.
3. **Un lenguaje común para todo.** Filtros, cantidades y condiciones se escriben igual en cualquier bloque. Es donde vive la reutilización: un `DealDamage` sirve para cien cartas porque la cantidad y el objetivo son expresiones.
4. **Referencias con nombre.** Objetivos (`t1`), resultados de efectos (`e1`), el objeto del evento (`event.object`) o la propia carta (`self`). Nada por posición ni por heurística.
5. **Una sola forma canónica.** Sin valores por defecto escritos, con orden fijo y con las convenciones como reglas del validador. Dos traducciones correctas de la misma carta son idénticas byte a byte.
6. **Las palabras clave también son datos.** Prowess, Ward o Equip se definen una vez en una biblioteca y la carta solo las nombra.
7. **Los mismos eventos que el registro del motor.** Los disparadores y los reemplazos se escriben sobre el mismo catálogo de eventos que el motor anota. Una sola lista sirve para las dos cosas.
8. **Crece añadiendo.** Un bloque nuevo nunca rompe cartas viejas. Lo que no se puede expresar se marca como no soportado, con el motivo.

## Estructura de una carta

Una carta es una lista de habilidades. Cada habilidad tiene como mucho cuatro partes, y todas se escriben con el mismo lenguaje común. Lo que no es propio de la carta (qué hace cada bloque, qué eventos existen, cómo funciona Ward) vive en tres bibliotecas compartidas.

[Diagrama en el documento original: estructura de una carta en v2 · 3 bibliotecas compartidas]

La carta nunca repite información que ya está en una biblioteca. Por eso es corta, y por eso una corrección en un bloque o en una palabra clave arregla a la vez todas las cartas que la usan.

## El lenguaje común: referencias, filtros, cantidades y condiciones

Estas cuatro piezas son el pegamento entre bloques, y todos los bloques las usan igual. Si están bien diseñadas, la mayoría de cartas nuevas no necesitan bloques nuevos: solo combinaciones nuevas de estas piezas.

**Referencias**: a quién o a qué apunta un efecto.

| Referencia | Qué es | Sustituye en v1 a |
| --- | --- | --- |
| `self` | Esta carta o este objeto | `SOURCE` |
| `you`, `opponent`, `each_player` | Jugadores, relativos al controlador | `CONTROLLER`, `OPPONENT` |
| `t1`, `t2`… | Objetivos declarados en la habilidad | `TARGET_1`, `TARGET_2` y `_clave_de_efecto` |
| `e1.result` | Lo que produjo el efecto `e1`: la ficha creada, la carta movida | `PREVIOUS_TARGET` |
| `event.object`, `event.player`, `event.source` | Las partes del evento que disparó la habilidad | `EVENT_OBJECT` |
| `attached` | Lo que encanta o equipa esta carta | `ATTACHED` |
| `each` | El elemento actual dentro de un «por cada» | No existía |

**Filtros**: eligen objetos o jugadores. Los campos se combinan con Y; `any_of` da O y `not` niega. La zona por defecto es el campo de batalla.

```json
{"types": ["Creature"], "subtypes": ["Rabbit"], "controller": "you",
 "not": {"is": ["Self"]}, "power": {"<=": 2}}
```

**Cantidades**: un número, `X` o una expresión que se calcula al usarla.

```json
3
"X"
{"count": {"types": ["Land"], "controller": "you"}}
{"power": "t1"}
{"counters": {"on": "self", "kind": "PlusOnePlusOne"}}
{"sum": [{"count": {"is": ["Token"], "controller": "you"}}, 1]}
{"cast_this_turn": {"by": "you", "filter": {"types": ["Instant"]}}}
```

**Condiciones**: comparan cantidades o comprueban filtros, y se combinan con `all`, `any` y `not`.

```json
{"compare": [{"toughness": "event.object"}, ">", {"power": "event.object"}]}
{"exists": {"subtypes": ["Otter"], "controller": "you"}}
{"matches": ["event.object", {"types": ["Creature"]}]}
{"done": "e1"}
```

El sitio donde va la condición dice cuándo se comprueba. Así desaparece la ambigüedad de v1, donde la misma condición cabía en tres sitios:

- `if` de un disparo: al disparar y otra vez al resolver (regla 603.4).
- `if` de un efecto: solo al resolver ese efecto.
- `while` de una estática: siempre que se consulta.

## Habilidades y bloques

Cada habilidad es de uno de cinco tipos, cada tipo tiene una forma fija, y lo que varía entre cartas son los bloques y sus parámetros.

```json
{"kind": "spell",     "targets": {...}, "effects": [...]}
{"kind": "activated", "cost": [...], "timing": "Sorcery", "targets": {...}, "effects": [...]}
{"kind": "triggered", "when": {...}, "if": {...}, "optional": true, "effects": [...]}
{"kind": "static",    "continuous": {...} | "replace": {...} | "cost_mod": {...} | "rule": {...}}
{"kind": "keyword",   "name": "Ward", "cost": [{"mana": "{2}"}]}
```

**Objetivos.** Se declaran una vez por habilidad y los efectos los nombran. El número por defecto es exactamente uno.

```json
"targets": {"t1": {"filter": {"types": ["Creature"], "controller": "opponent"}},
            "t2": {"filter": {"any_of": [{"types": ["Creature"]}, {"player": "any"}]}, "count": [0, 1]}}
```

**Efectos.** Cada uno tiene un `id`, el bloque que ejecuta (`do`) y sus parámetros. Además, cualquier efecto admite los mismos campos comunes: `if`, `optional`, `chooser`, `for_each` y `until`.

```json
{"id": "e1", "do": "DealDamage", "amount": {"power": "t1"}, "target": "t2", "source": "t1"}
{"id": "e2", "do": "ModifyPT", "target": "t1", "power": 2, "toughness": 1, "until": "EndOfTurn"}
{"id": "e3", "do": "DrawCards", "player": "you", "amount": 1, "if": {"done": "e2"}}
```

**Costes.** Son una lista de piezas, y sirven igual para activar, para pagar costes adicionales o para el pago que exige Ward.

```json
[{"mana": "{2}{G}"}, {"tap": "self"}, {"sacrifice": {"types": ["Creature"]}},
 {"discard": {"types": ["Land"]}}, {"pay_life": 2}, {"loyalty": -3}]
```

**El registro de bloques.** Cada bloque se declara una sola vez en Python, con sus parámetros tipados y los eventos que emite. Todo lo demás se genera desde ahí: el JSON Schema para el LLM, el validador, la ficha de documentación, la exportación a OWL y la tabla de cobertura.

```python
@bloque("DealDamage", version=1, emite=["DamageDealt"])
class DealDamage(Efecto):
    amount: Cantidad
    target: Ref
    source: Ref = "self"
```

**Capas.** Los bloques continuos no dicen su capa en la carta: la pone el registro, siguiendo la regla 613. El motor los aplica por capa y, dentro de la misma capa, por orden de llegada. Por eso Control Magic, un aura que da +2/+2 y una que cambia el tipo conviven sin que ninguna carta tenga que saber de las otras.

| Bloque continuo | Capa |
| --- | --- |
| `ChangeControl` | 2 |
| `AddType`, `SetType` | 4 |
| `SetColor` | 5 |
| `AddAbility`, `RemoveAbility` | 6 |
| `DefinePT` («su fuerza es igual a…») | 7a |
| `SetPT` | 7b |
| `ModifyPT` | 7c |

## Mecánicas difíciles

Esta es la prueba de que la forma escala: las mecánicas que v1 no puede expresar entran en v2 como bloques o campos nuevos, sin cambiar la estructura de la carta. Todas son mecánicas generales del reglamento, no casos de una carta.

| Mecánica | Ejemplo | En v1 | En v2 |
| --- | --- | --- | --- |
| Efecto de reemplazo | Leyline of the Void: lo que fuera al cementerio rival va al exilio | No se puede | Estática `replace` sobre el evento `ZoneChange` |
| Entra girado o con contadores | Tierras duales, criaturas con contadores | Bloque especial `EnterTapped` | El mismo `replace` sobre su propia entrada; desaparece `EnterTapped` |
| Prevención | Fog: se previene todo el daño de combate | No se puede | Efecto que añade un `replace` con `prevent` hasta fin de turno |
| Disparo retardado | Sneak Attack: se sacrifica al inicio del siguiente paso final | No se puede | Bloque `DelayedTrigger` con su propio `when` y efectos |
| Por cada | «Por cada criatura destruida, su controlador crea una ficha» | Solo con recuentos | Campo común `for_each` con la referencia `each` |
| Modal | Los Charms: «elige uno» | `mode_id` suelto por efecto | `modes` con `choose` y una lista de opciones completas |
| Coste adicional o alternativo | Bone Splinters: sacrificar una criatura para lanzarlo | No se puede | `additional_cost` y `alt_costs` en el hechizo |
| Contrarrestar | Counterspell | No se puede | Bloque `Counter` con un objetivo en la zona `Stack` |
| Cambio de control | Control Magic | No se puede | Continuo `ChangeControl` en capa 2 sobre `attached` |
| Cambio de tipo | «La tierra encantada es un Swamp» | No se puede | Continuo `SetType` en capa 4 |
| Elecciones que la carta recuerda | «Al entrar, elige un color» | No se puede | Bloque `Choose` que guarda un valor con nombre, legible como cantidad o filtro |
| Planeswalkers | Lealtad inicial y habilidades ±N | Parcial | `loyalty` en la carta y la pieza de coste `loyalty` |
| Cartas de varias caras | Transformar, Aventura, doble cara modal | No se puede | `layout` y una lista `faces`, cada cara con sus habilidades |
| Palabras clave con coste | Ward, Equip, Offspring | Doble: en `keywords` y en una habilidad con `implements_keyword` | Una sola línea; la biblioteca de palabras clave la expande |

Tres de ellas escritas en v2. En la segunda, e1 es el efecto anterior que puso la criatura en el campo:

```json
{"kind": "static",
 "replace": {"event": {"event": "ZoneChange", "to": "Graveyard",
                       "object": {"zone": "Any", "owner": "opponent"}},
             "modify": {"to": "Exile"}}}
```

```json
{"id": "e2", "do": "DelayedTrigger",
 "when": {"event": "StepBegins", "step": "End", "next": true},
 "effects": [{"id": "e3", "do": "Sacrifice", "target": "e1.result"}]}
```

```json
{"keyword": "Ward",
 "params": {"cost": "Cost"},
 "expands_to": [{"kind": "triggered",
   "when": {"event": "BecomesTarget", "object": "self",
            "by": {"controller": "opponent"}},
   "effects": [{"id": "e1", "do": "CounterUnlessPays",
                "target": "event.source", "cost": {"param": "cost"}}]}]}
```

La tercera vive en la biblioteca de palabras clave, no en la carta: la carta solo escribe `{"kind": "keyword", "name": "Ward", "cost": [{"mana": "{2}"}]}`.

**Lo que queda fuera a propósito:** las cartas que cambian el propio juego (Mindslaver, subjuegos, reiniciar la partida) y las dependencias entre efectos de la misma capa (regla 613.8). Esto último es trabajo del núcleo del motor, no del esquema.

## Ejemplos del starter

He reescrito seis cartas del starter en v2. Ocupan de media un 20 % de lo que ocupan en v1 (sin contar el texto Oracle en ninguna de las dos), y en ningún caso hace falta una convención del README para leerlas.

| Carta | v1 (caracteres) | v2 (caracteres) | v2 / v1 |
| --- | --- | --- | --- |
| Rabid Gnaw | 1 801 | 424 | 24 % |
| Blossoming Sands | 2 866 | 425 | 15 % |
| Fecund Greenshell | 4 553 | 876 | 19 % |
| Carrot Cake | 3 830 | 608 | 16 % |
| Alania's Pathmaker | 1 493 | 410 | 27 % |
| Stormcatch Mentor | 1 039 | 367 | 35 % |

Medido sobre el JSON compacto. En líneas con sangría de 2, Fecund Greenshell pasa de 320 a 111.

**Rabid Gnaw**: «Target creature you control gets +1/+0 until end of turn. Then it deals damage equal to its power to target creature you don't control.» Los dos objetivos tienen nombre y el daño lee la fuerza de `t1` cuando se resuelve, ya con el +1. «No controlas» no es lo mismo que «controla un rival» en multijugador, por eso es `not`.

```json
{"schema": "magic-card/2", "name": "Rabid Gnaw", "mana_cost": "{1}{R}",
 "types": {"card": ["Instant"]},
 "abilities": [{"kind": "spell",
   "targets": {"t1": {"filter": {"types": ["Creature"], "controller": "you"}},
               "t2": {"filter": {"types": ["Creature"], "not": {"controller": "you"}}}},
   "effects": [
     {"id": "e1", "do": "ModifyPT", "target": "t1", "power": 1, "until": "EndOfTurn"},
     {"id": "e2", "do": "DealDamage", "source": "t1", "target": "t2", "amount": {"power": "t1"}}]}]}
```

**Blossoming Sands**: entra girada, al entrar ganas 1 vida y gira para {G} o {W}. «Entra girada» ya no es un bloque especial: es un reemplazo sobre su propia entrada. `Enters` es una abreviatura de la biblioteca de eventos (`ZoneChange` con destino el campo de batalla).

```json
{"schema": "magic-card/2", "name": "Blossoming Sands", "types": {"card": ["Land"]},
 "abilities": [
   {"kind": "static", "replace": {"event": {"event": "Enters", "object": "self"},
                                "modify": {"tapped": true}}},
   {"kind": "triggered", "when": {"event": "Enters", "object": "self"},
    "effects": [{"id": "e1", "do": "GainLife", "player": "you", "amount": 1}]},
   {"kind": "activated", "cost": [{"tap": "self"}],
    "effects": [{"id": "e1", "do": "AddMana", "one_of": ["{G}", "{W}"]}]}]}
```

**Fecund Greenshell**: la carta más complicada del starter. En el filtro del disparo, `it` es el objeto que se está comprobando, así que «resistencia mayor que su fuerza» se escribe sin bloque nuevo. La «estática de diez tierras» es un `while`.

```json
{"schema": "magic-card/2", "name": "Fecund Greenshell", "mana_cost": "{3}{G}{G}",
 "types": {"card": ["Creature"], "sub": ["Elemental", "Turtle"]}, "power": 4, "toughness": 6,
 "abilities": [
   {"kind": "keyword", "name": "Reach"},
   {"kind": "static",
    "while": {"compare": [{"count": {"types": ["Land"], "controller": "you"}}, ">=", 10]},
    "continuous": {"do": "ModifyPT", "affected": {"types": ["Creature"], "controller": "you"},
                   "power": 2, "toughness": 2}},
   {"kind": "triggered",
    "when": {"event": "Enters",
             "object": {"types": ["Creature"], "controller": "you",
                        "toughness": {">": {"power": "it"}}}},
    "effects": [
      {"id": "e1", "do": "LookAtTop", "player": "you", "amount": 1},
      {"id": "e2", "do": "MoveZone", "object": "e1.result", "to": "Battlefield",
       "tapped": true, "optional": true,
       "if": {"matches": ["e1.result", {"types": ["Land"]}]}},
      {"id": "e3", "do": "MoveZone", "object": "e1.result", "to": "Hand",
       "if": {"not": {"matches": ["e1.result", {"types": ["Land"]}]}}}]}]}
```

Las otras tres siguen el mismo patrón. Carrot Cake usa un disparo con `any_of` («al entrar y al sacrificarla»). Alania's Pathmaker exilia `{"top_of_library": "you"}` y da permiso de jugar `e1.result` hasta el final de tu próximo turno. Stormcatch Mentor tiene dos líneas de palabra clave y un `cost_mod`.

## Forma canónica y validador

Una función `canonicalizar()` deja cada carta en su única forma correcta, y el validador exige que la carta ya esté así. Con eso, comparar dos traducciones es un `==`, y si difieren, el diff por ruta dice exactamente en qué discrepan. Ese diff es el paso «Comparar» de tu pipeline.

**Reglas de la forma canónica**

1. Las claves van en el orden del registro.
2. Las listas cuyo orden no significa nada se ordenan: tipos, subtipos y colores. Las habilidades y los efectos mantienen el orden impreso.
3. Los valores por defecto no se escriben: `count` [1, 1], zona `Battlefield`, `optional` falso, `source` `self`.
4. Los ids son secuenciales en orden de lectura: `t1`, `t2`… y `e1`, `e2`… por habilidad.
5. Nombres: bloques, eventos, tipos, zonas, pasos y palabras clave en PascalCase; campos en snake_case; referencias en minúscula.
6. Si hay abreviatura de evento (`Enters`, `Dies`, `Leaves`), se usa la abreviatura.
7. El coste de maná se escribe una sola vez, en la carta, con el genérico primero y los colores en orden WUBRG. En v1 se repetía dentro del hechizo.
8. Las convenciones del README pasan a ser reglas: «entra girado» siempre es un `replace`, «que no controlas» siempre es `not`, y una palabra clave de la biblioteca nunca se expande en la carta. Además, un mismo nombre de campo significa siempre lo mismo en todos los bloques: to es siempre una zona y target, siempre una referencia.

**Qué comprueba el validador, además de los tipos**

- **Referencias:** cada una existe y está en un sitio donde tiene sentido. `t1` debe estar declarado, `e1` debe ir antes, `event.*` solo en disparos, `attached` solo en auras y equipos, `each` solo dentro de `for_each` e `it` solo dentro de filtros.
- **Bloques:** cada `do` existe en el registro y sus parámetros encajan con sus tipos.
- **Sitio de las condiciones:** `while` solo en estáticas, y el `if` de un disparo solo en disparos.
- **Forma canónica:** `canonicalizar(carta) == carta`.
- **Avisos:** un objetivo declarado que ningún efecto usa, un `for_each` que nunca usa `each`, o un efecto opcional sin nadie que elija.

Si algo falla, el traductor recibe la lista de errores y lo intenta otra vez. Solo después pasa a revisión humana.

## Versiones, cobertura y migración

El esquema crece añadiendo bloques al registro, y cada carta sabe en qué estado está. Así el informe de cobertura sale directamente de los datos.

**Versiones**

- La carta declara `"schema": "magic-card/2"` y cada bloque tiene su propia versión en el registro.
- Añadir un bloque o un campo opcional no rompe nada.
- Cambiar los parámetros de un bloque crea una versión nueva de ese bloque, con un script que migra las cartas que lo usan.

**Estado de cada carta**

| Estado | Significa |
| --- | --- |
| Soportada | Todos sus bloques están implementados y tienen tests |
| Traducida | Es válida, pero usa bloques que aún no están implementados |
| No soportada | No se puede expresar; lleva `reason` con el motivo |

Cada carta guarda también su texto Oracle y su `oracle_id` de Scryfall, para poder rastrearla. El informe de cobertura lista los bloques pendientes ordenados por cuántas cartas desbloquea cada uno: es la entrada de la fase de planificar del pipeline y la forma de medir tu curva.

**El OWL**, si lo quieres, se genera desde el registro: cada bloque es una clase y sus parámetros son propiedades. Ya no se edita a mano.

**Migración desde v1**

| v1 | v2 |
| --- | --- |
| `TARGET_1`, `TARGET_2` y `_clave_de_efecto` | `targets` con nombre: `t1`, `t2` |
| `PREVIOUS_TARGET` | `eN.result` del efecto anterior |
| `EVENT_OBJECT`, `SOURCE`, `ATTACHED` | `event.object`, `self`, `attached` |
| `EnterTapped` | `replace` sobre la propia entrada con `tapped` |
| `implements_keyword` más la palabra en `keywords` | Una línea `keyword` y la biblioteca |
| `condition_groups` con `OR` | `any_of` |
| `if_effect_accepted` | `{"done": "eN"}` |
| `mode_id` en cada efecto | `modes` con sus opciones |
| Coste de maná repetido en `PayMana` | Solo `mana_cost` en la carta |
| `logical_operator: NONE` y campos vacíos | Se omiten |

Un script convierte las 39 cartas. La prueba de que la migración es correcta: con el registro de eventos y el RNG por partida (fases F0 y F1), jugar las mismas partidas con semilla fija usando los mazos en v1 y en v2 debe dar registros idénticos.

Adaptar el compilador y el intérprete a las referencias con nombre es trabajo del núcleo, y por tanto tuyo. Los bloques ya existentes cambian poco: sobre todo, de dónde leen sus parámetros.

## Decisiones

Decididas con Mario el 3 de diciembre. Los ejemplos de arriba usan la forma corta, con los campos en la raíz; con estas decisiones, esos campos irían dentro de `faces[0]` y los nombres de las bibliotecas estarían en inglés.

| Tema | Decisión | Qué implica |
| --- | --- | --- |
| Idioma | Inglés para el esquema, las bibliotecas y la documentación pública | Es el idioma del Oracle, del reglamento y de quien lo vaya a leer. El código del motor puede seguir en español por ahora |
| Multijugador | Sí, pensando en Commander a 4 | Referencias de jugador nuevas: `each_opponent`, `defending_player`, `chosen_player` y objetivos de jugador con filtro. El esquema lo soporta ya; el motor (orden APNAP, combate contra varios jugadores, zona de mando, daño de comandante) sigue 1 contra 1 hasta después de F3 |
| Palabras clave | Todas como datos, sobre puntos de regla del núcleo | Fiel a la idea del proyecto aunque haya que reescribir el combate. Ver la sección siguiente |
| Fichas | Una ficha es una carta | `CreateToken` recibe una definición con el mismo tipo `Card` (caras, tipos, habilidades) o una referencia a la biblioteca de fichas (Food, Treasure, Clue, Rabbit 1/1). Al crearse, cada ficha es un objeto aparte. Las copias usan `CreateCopyToken` con sus excepciones |
| Caras | `faces` siempre, con `layout` | Todas las cartas validan contra el mismo modelo. El JSON guardado omite los campos vacíos, y una herramienta muestra la vista completa con todo a `null` cuando haga falta |
| JSON-LD y OWL | Uno de verdad, generado desde el registro | Ver la guía paso a paso más abajo |

## Palabras clave como datos: los puntos de regla

Para que todas las palabras clave sean datos, el núcleo expone una lista cerrada de **puntos de regla**. Un punto de regla es una pregunta que el motor se hace siempre en el mismo momento, por ejemplo «¿puede esta criatura bloquear a esa?» o «¿cuánto daño es letal para esta criatura?». Para responderla, junta las reglas que aportan todas las habilidades activas. Las palabras clave se convierten en datos sobre esos puntos.

| Palabra clave | Punto de regla | Qué aporta |
| --- | --- | --- |
| Flying | `CanBlock` | Solo la bloquean criaturas con Flying o Reach |
| Reach | `CanBlock` | Ninguna regla propia; la lee la restricción de Flying |
| Menace | `BlockRequirement` | Hacen falta al menos dos bloqueadores |
| Defender | `CanAttack` | No puede atacar |
| Haste | `SummoningSickness` | Ignora la enfermedad de invocación |
| Vigilance | `AttackCost` | Atacar no la gira |
| First strike | `CombatDamageStep` | Hace daño en el paso de primer golpe |
| Double strike | `CombatDamageStep` | Hace daño en los dos pasos |
| Trample | `DamageAssignment` | El daño que sobra sobre el letal puede ir al jugador |
| Deathtouch | `LethalDamage` | Cualquier cantidad de daño suyo cuenta como letal |
| Lifelink | `DamageDealt` | Su controlador gana tanta vida como daño hace, sin usar la pila |
| Indestructible | `Destroy` | No se destruye, ni por efecto ni por daño letal |
| Hexproof | `CanBeTargeted` | No puede ser objetivo de lo que controlan los rivales |

En la biblioteca, cada una es una estática de tipo `rule` (antes la llamaba `restrict`) que apunta a su punto de regla:

```json
{"keyword": "Flying",
 "expands_to": [{"kind": "static",
   "rule": {"point": "CanBlock", "subject": "self",
            "allow_only": {"blocker": {"any_of": [{"has": "Flying"}, {"has": "Reach"}]}}}}]}

{"keyword": "Trample",
 "expands_to": [{"kind": "static",
   "rule": {"point": "DamageAssignment", "subject": "self",
            "excess_to": "defending_player"}}]}
```

Los mismos puntos sirven para cartas sin palabra clave: «no puede ser bloqueada salvo por dos o más criaturas», «las criaturas que controlas pueden atacar como si tuvieran prisa» o «la criatura encantada no puede bloquear».

La regla de trabajo queda así: una palabra clave nueva es solo datos si su punto de regla ya existe. Un punto de regla nuevo es trabajo del núcleo, y por tanto tuyo. Reescribir el combate consiste en que `_puede_bloquear`, `_paso_danio` y compañía pregunten a estos puntos en vez de comprobar nombres de palabras clave.

## Guía: JSON-LD y OWL paso a paso

Son seis pasos: los cuatro primeros encajan en F4 y los dos últimos en F6. Nada se escribe a mano; todo sale del registro de bloques.

**Cómo encajan las tres piezas**

- **El modelo tipado** (Pydantic) dice qué carta es válida. Es lo único que escribes.
- **El `@context` de JSON-LD** da a cada clave y a cada nombre un identificador global. Con él, cada carta en JSON es también un grafo RDF, sin cambiar ni una coma.
- **La ontología OWL** describe ese vocabulario: `DealDamage` es un `Effect`, `Dies` es un patrón de evento. Sirve para consultar, documentar y abrir en Protégé; el motor no la necesita.

**1. Elegir el espacio de nombres.** Una URL que controles y que no vaya a cambiar, por ejemplo `https://dipromm.github.io/magic/vocab#`. GitHub Pages publica la carpeta `docs/` del repo.

**2. Generar `context.jsonld` desde el registro.** Un script escribe una línea por cada campo cuyo valor es un nombre del vocabulario. `kind` y `do` pasan a ser el tipo RDF del objeto, así que un efecto con `"do": "DealDamage"` es literalmente de clase `DealDamage`. Los efectos se declaran como lista ordenada porque su orden importa.

```json
{"@context": {
  "@vocab": "https://dipromm.github.io/magic/vocab#",
  "kind": "@type",
  "do": "@type",
  "event": {"@type": "@vocab"},
  "to": {"@type": "@vocab"},
  "card": {"@type": "@vocab"},
  "sub": {"@type": "@vocab"},
  "effects": {"@container": "@list"}
}}
```

Para que esto funcione hace falta una regla más en la forma canónica: **un mismo nombre de campo significa siempre lo mismo en todos los bloques**. Por eso `to` es siempre una zona y `target` siempre una referencia; en `DealDamage` el campo `to` pasa a llamarse `target`.

**3. Dar a cada carta su contexto y su identidad.**

```json
{"@context": "https://dipromm.github.io/magic/context.jsonld",
 "@id": "urn:oracle:<oracle_id de Scryfall>",
 "schema": "magic-card/2", "name": "Flame Lash", "layout": "normal", "faces": [...]}
```

**4. Generar la ontología desde el registro.** Cada bloque es una clase, cada evento y cada palabra clave un individuo o una clase de su biblioteca, y los comentarios salen de la documentación del bloque.

```turtle
@prefix mtg:  <https://dipromm.github.io/magic/vocab#> .
@prefix owl:  <http://www.w3.org/2002/07/owl#> .
@prefix rdf:  <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

mtg:Effect     a owl:Class .
mtg:DealDamage a owl:Class ;
    rdfs:subClassOf mtg:Effect ;
    rdfs:comment "Deals an amount of damage from a source to a target."@en .
mtg:amount     a rdf:Property ; rdfs:domain mtg:Effect .
mtg:Dies       a mtg:EventPattern ;
    rdfs:comment "Shorthand for ZoneChange from Battlefield to Graveyard."@en .
```

**5. Comprobarlo con un test.** Cargar las 39 cartas con `rdflib` (ya lo usas) y verificar que cada identificador que aparece está definido en la ontología. Así ningún término queda sin documentar. En los tests se carga el contexto desde el fichero local, para no depender de la red.

**6. Consultar y publicar.** Abrir `vocab.ttl` en Protégé, publicar `docs/` con GitHub Pages y dejar consultas de ejemplo en el README, como esta («cartas con un disparo que crea fichas»):

```sparql
PREFIX mtg: <https://dipromm.github.io/magic/vocab#>
PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
SELECT ?name WHERE {
  ?card mtg:name ?name ;
        mtg:faces/mtg:abilities ?ab .
  ?ab a mtg:triggered ;
      mtg:effects/rdf:rest*/rdf:first ?e .
  ?e a mtg:CreateToken .
}
```
