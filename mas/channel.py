"""Canal con el usuario: lo que el bucle necesita decirle y preguntarle.

`Channel` es la interfaz; M7 la implementa con Telegram. `ConsoleChannel` sirve para probar
el piloto a mano en una terminal (avisos por pantalla, respuestas por teclado).
"""


from mas import questions


class Channel:
    listens = False  # True si `idle` se queda escuchando órdenes (Telegram)

    def stop_requested(self):
        """¿Ha pedido el usuario parar el piloto (/stop)? El bucle lo mira entre etapas."""
        return False

    def notify(self, text):
        """Aviso sin respuesta."""
        raise NotImplementedError

    def ask(self, step_id, question, options):
        """Pregunta con opciones [(letra, texto)]. Devuelve la letra elegida o None si no responde."""
        raise NotImplementedError

    def decide(self, step_id, q, default_after_min=None):
        """Pregunta validada (`questions.Question`). Devuelve (respuesta, fuente): la clave de la opción
        o el texto libre, y la fuente `user`, `text` o `default` (se aplicó la recomendada porque no
        hubo respuesta en `default_after_min`; None = sin límite). (None, None) si el usuario pausa.
        Por defecto cae en `ask` con las opciones (la recomendada primero)."""
        text, _ = questions.render(q, step_id)
        short = "\n".join(text.splitlines()[:3])
        answer = self.ask(step_id, short, [(o.key, o.text) for o in questions.ordered(q)])
        return (answer, "user") if answer else (None, None)

    def approve(self, step_id, text, review=None):
        """Enseña `text` (el plan) y espera el OK. True si lo da, False si no, o ("revise", comentario) si pide
        revisarlo (el bucle reabre el paso con ese comentario). `review` es el veredicto del revisor de planes
        ({verdict, points, suggested}) o None."""
        raise NotImplementedError

    def wait_manual(self, step_id):
        """Espera a que el usuario marque hecho un paso manual. False si no puede esperar más."""
        raise NotImplementedError

    def attach(self, controller):
        """Recibe el bucle (request_pause, request_resume, skip, retry, step_status) para las órdenes."""

    def pump(self):
        """El bucle lo llama entre etapas: aquí se aplican las órdenes recibidas (/pause...)."""

    def idle(self, outcome):
        """El bucle se ha parado. True si hay que volver a intentarlo tras esperar órdenes; False para salir."""
        return False

    def start(self):
        """Arranca lo que haga falta en segundo plano (sondeo de Telegram). False si no se pudo."""
        return True

    def close(self):
        """Para lo que `start` arrancó."""


class ConsoleChannel(Channel):
    def __init__(self, input_fn=input, print_fn=print):
        self._input, self._print = input_fn, print_fn

    def notify(self, text):
        self._print(f"[aviso] {text}")

    def ask(self, step_id, question, options):
        self._print(f"[pregunta {step_id}] {question}")
        for letter, text in options:
            self._print(f"  {letter}: {text}")
        letters = {letter for letter, _ in options}
        while True:
            answer = self._input("Respuesta: ").strip().upper()
            if answer in letters:
                return answer
            if not answer:
                return None

    def approve(self, step_id, text, review=None):
        if review:
            self._print(f"[revisor de plan {step_id}] {review['verdict']}: " + "; ".join(review["points"]))
        self._print(f"[OK {step_id}] plan:\n{text}")
        return self._input("¿Lo apruebas? (s/n): ").strip().lower() in ("s", "si", "sí", "y", "yes")

    def wait_manual(self, step_id):
        return self._input(f"Paso manual {step_id}: escribe 'hecho' cuando lo termines: "
                           ).strip().lower() in ("hecho", "h", "s", "si", "sí")
