"""Servidor HTTP local que imita lo justo de la Bot API de Telegram. Nunca se habla con el real.

Rutas: POST /bot<token>/<método> con cuerpo JSON. Métodos: getMe, getUpdates (respeta `offset`),
sendMessage (rechaza más de 4096 caracteres), answerCallbackQuery, editMessageReplyMarkup.

Fallos programados (se consumen uno por petición, en orden, para cualquier método):
  ("status", 429, {"retry_after": 2})   respuesta de error de la API
  ("status", 500)                       error del servidor
  ("drop",)                             corta la conexión sin responder
  ("body", {...})                       responde 200 con ese JSON tal cual
"""
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = "123456:SECRET-TOKEN-abc"
CHAT = 4242


class FakeTelegram:
    def __init__(self, token=TOKEN):
        self.token = token
        self.requests = []      # [(método, payload)] de todos los intentos, también los fallidos
        self.delivered = []     # solo las peticiones que no recibieron un fallo programado
        self.updates = []       # updates pendientes de confirmar
        self.failures = []
        self._next_update = 100
        self._next_message = 1
        self._lock = threading.Lock()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    payload = json.loads(raw or b"{}")
                except ValueError:
                    payload = {}
                fake._handle(self, payload)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

    # ---- cómo se rellena ----
    def add_message(self, text, chat=CHAT, name="Mario"):
        with self._lock:
            uid, self._next_update = self._next_update, self._next_update + 1
            self.updates.append({"update_id": uid, "message": {
                "message_id": uid, "date": 1, "text": text,
                "chat": {"id": chat, "type": "private", "first_name": name},
                "from": {"id": chat, "first_name": name}}})
        return uid

    def add_callback(self, data, chat=CHAT, message_id=1, cb_id=None):
        with self._lock:
            uid, self._next_update = self._next_update, self._next_update + 1
            self.updates.append({"update_id": uid, "callback_query": {
                "id": cb_id or f"cb{uid}", "data": data, "from": {"id": chat, "first_name": "Mario"},
                "message": {"message_id": message_id, "chat": {"id": chat, "type": "private"}}}})
        return uid

    # ---- consultas para los tests ----
    def calls(self, method):
        with self._lock:
            return [p for m, p in self.delivered if m == method]

    def sent_texts(self):
        return [p.get("text", "") for p in self.calls("sendMessage")]

    # ---- servidor ----
    def _reply(self, h, status, body):
        data = json.dumps(body).encode("utf-8")
        h.send_response(status)
        h.send_header("Content-Type", "application/json")
        h.send_header("Content-Length", str(len(data)))
        h.end_headers()
        h.wfile.write(data)

    def _handle(self, h, payload):
        prefix = f"/bot{self.token}/"
        if not h.path.startswith(prefix):
            return self._reply(h, 401, {"ok": False, "error_code": 401, "description": "Unauthorized"})
        method = h.path[len(prefix):]
        with self._lock:
            self.requests.append((method, payload))
            failure = self.failures.pop(0) if self.failures else None
            if not failure:
                self.delivered.append((method, payload))
        if failure:
            kind = failure[0]
            if kind == "drop":
                try:
                    h.connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                h.connection.close()
                return None
            if kind == "body":
                return self._reply(h, 200, failure[1])
            code = failure[1]
            params = failure[2] if len(failure) > 2 else {}
            desc = "Too Many Requests: retry after %s" % params.get("retry_after") if code == 429 \
                else "Internal Server Error"
            return self._reply(h, code, {"ok": False, "error_code": code, "description": desc,
                                         "parameters": params})
        if method == "getMe":
            return self._reply(h, 200, {"ok": True, "result": {"id": 1, "is_bot": True,
                                                               "username": "mas_test_bot", "first_name": "MAS"}})
        if method == "getUpdates":
            offset = payload.get("offset")
            with self._lock:
                if offset is not None:
                    self.updates = [u for u in self.updates if u["update_id"] >= offset]
                batch = list(self.updates)[: payload.get("limit", 100)]
            if not batch:
                time.sleep(min(float(payload.get("timeout", 0)), 0.05))
            return self._reply(h, 200, {"ok": True, "result": batch})
        if method == "sendMessage":
            text = payload.get("text", "")
            if not text:
                return self._reply(h, 400, {"ok": False, "error_code": 400,
                                            "description": "Bad Request: message text is empty"})
            if len(text) > 4096:
                return self._reply(h, 400, {"ok": False, "error_code": 400,
                                            "description": "Bad Request: message is too long"})
            with self._lock:
                mid, self._next_message = self._next_message, self._next_message + 1
            return self._reply(h, 200, {"ok": True, "result": {"message_id": mid,
                                                               "chat": {"id": payload.get("chat_id")}}})
        return self._reply(h, 200, {"ok": True, "result": True})
