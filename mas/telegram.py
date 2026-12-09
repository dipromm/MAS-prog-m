"""Canal de Telegram con la Bot API por long polling, solo con la biblioteca estándar.

Piezas:
  Api              llamadas HTTP con reintentos (red, 5xx, 429) y el token siempre ocultado.
  Inbox            SQLite: offset del sondeo, órdenes y respuestas recibidas, y cola de salida.
  Poller           hilo que sondea getUpdates, guarda lo recibido y contesta al momento
                   /status, /budget y /log; las órdenes que cambian el estado las deja en SQLite.
  TelegramChannel  la interfaz Channel del bucle: avisos, preguntas con botones y órdenes entre etapas.

Seguridad: el token solo vive dentro de `Api` y de la URL de cada petición. Ninguna excepción,
log ni repr lo contiene (los mensajes se limpian y las excepciones se lanzan `from None`).
Solo se atiende al chat TELEGRAM_CHAT_ID; cualquier otro se ignora sin responder.
"""
import json
import os
import re
import socket
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from contextlib import closing
from datetime import datetime
from pathlib import Path

from mas import questions
from mas.channel import Channel

LIMIT = 4096          # caracteres máximos por mensaje de Telegram
OUTBOX_MAX = 200      # mensajes pendientes de enviar que se conservan si Telegram no responde
DEFAULT_BASE = "https://api.telegram.org"
STEP_RE = re.compile(r"^F\d+-\d+[a-z]?$")
DETAILS, PAUSE = "DET", "PAUSE"                 # botones fijos de cada pregunta
SKIP_CB = re.compile(r"^s(\d+):(YES|NO)$")      # botones de la confirmación de /skip
SAME_HOST_STALE = 5                             # lease_s * esto: tope de un lock de este equipo con pid vivo
READ_ONLY = ("status", "budget", "log", "credit")          # se contestan desde el hilo, sin esperar al bucle
QUEUED = ("pause", "resume", "skip", "retry", "revisar", "stop")    # las aplica el bucle entre etapas
CHANGING = ("resume", "retry", "skip", "revisar")           # las que hacen salir a `idle` de la espera
YES = ("ok", "si", "sí", "s", "vale", "yes", "y", "aprobado")
NO = ("no", "n", "rechazar", "rechazado")
HELP = ("Comandos:\n/status  fase, paso en curso y gasto de hoy\n/budget  gasto frente a presupuestos\n"
        "/pause  para al terminar la etapa en curso\n/resume  quita la pausa\n"
        "/skip F3-6  da el paso por hecho\n/retry [F3-6]  reencola pasos bloqueados\n"
        "/log F3-6  últimas 10 líneas del registro del paso\n"
        "/revisar F3-6 comentario  reabre el paso con tu comentario (decisiones que no te gustan)\n"
        "/stop  termina la etapa en curso y cierra el piloto\n"
        "/credit  estado de los créditos de API\n/credit on  los reactiva tras agotarse (off: fuerza la suscripción)")


class TelegramError(Exception):
    pass


def host_key():
    """Identifica el equipo y el sistema (un pid de WSL no vale en Windows y al revés)."""
    return f"{socket.gethostname()}|{sys.platform}"


def pid_alive(pid):
    """¿Existe un proceso con ese pid en este equipo?"""
    if not isinstance(pid, int) or pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5  # acceso denegado: existe, pero no es nuestro
        try:
            code = ctypes.c_ulong()
            return bool(k.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259
        finally:
            k.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


# ---------- .env ----------

def load_env(path):
    """Pares CLAVE=valor de un .env (comentarios, `export`, comillas). {} si no existe."""
    path = Path(path)
    if not path.is_file():
        return {}
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$", line)
        if not m or line.lstrip().startswith("#"):
            continue
        value = m.group(2)
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[m.group(1)] = value
    return out


def save_env_var(path, key, value):
    """Pone `key=value` en el .env: sustituye la línea si existe, si no la añade al final."""
    path = Path(path)
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    pattern = re.compile(rf"^\s*(?:export\s+)?{re.escape(key)}\s*=")
    for i, line in enumerate(lines):
        if pattern.match(line):
            lines[i] = f"{key}={value}"
            break
    else:
        lines.append(f"{key}={value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


# ---------- mensajes ----------

def split_message(text, limit=LIMIT):
    """Parte `text` en trozos de hasta `limit` caracteres, cortando por saltos de línea si puede."""
    if not text:
        return []
    parts, rest = [], text
    while len(rest) > limit:
        cut = rest.rfind("\n", 0, limit + 1)
        if cut <= 0:
            chunk, rest = rest[:limit], rest[limit:]
        else:
            chunk, rest = rest[:cut], rest[cut + 1:]
        if chunk.strip():
            parts.append(chunk)
    if rest.strip():
        parts.append(rest)
    return parts


def _stderr_log(msg):
    print(f"[telegram] {msg}", file=sys.stderr)


# ---------- Api ----------

class Api:
    def __init__(self, token, base=DEFAULT_BASE, sleep=time.sleep, retries=3, backoff_s=1.0,
                 timeout_s=15, log=None):
        self._token = token
        self.base = base.rstrip("/")
        self._sleep, self.retries, self.backoff_s = sleep, retries, backoff_s
        self.timeout_s = timeout_s
        self.log = log or _stderr_log

    def __repr__(self):
        return f"Api(base={self.base!r})"

    __str__ = __repr__

    def redact(self, text):
        """Quita el token (y su parte secreta) de cualquier texto."""
        text = str(text)
        if self._token:
            text = text.replace(self._token, "***")
            secret = self._token.split(":", 1)[-1]
            if len(secret) >= 8:
                text = text.replace(secret, "***")
        return text

    def _once(self, method, body, timeout):
        """(estado, datos): 'ok' | 'retry' (con espera o None) | 'fail', y un mensaje o resultado."""
        req = urllib.request.Request(f"{self.base}/bot{self._token}/{method}", data=body, method="POST",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            raw = e.read()
        except Exception as e:  # red, DNS, cortes, tiempo agotado: nunca se muestra el texto original
            return "retry", (None, f"error de red ({type(e).__name__})")
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError
        except ValueError:
            return "retry", (None, "respuesta que no es JSON")
        if data.get("ok"):
            return "ok", data.get("result")
        code = data.get("error_code") or 0
        desc = data.get("description") or f"error {code}"
        if code == 429:
            wait = (data.get("parameters") or {}).get("retry_after")
            return "retry", (float(wait) if wait else None, desc)
        if code >= 500:
            return "retry", (None, desc)
        return "fail", desc

    def call(self, method, params=None, timeout=None):
        """Llama a un método de la Bot API y devuelve `result`. Lanza TelegramError sin el token."""
        body = json.dumps(params or {}).encode("utf-8")
        wait_timeout = (timeout or 0) + self.timeout_s
        last = ""
        for attempt in range(self.retries + 1):
            state, data = self._once(method, body, wait_timeout)
            if state == "ok":
                return data
            if state == "fail":
                raise TelegramError(self.redact(f"{method}: {data}")) from None
            wait, last = data
            self.log(self.redact(f"{method}: {last}; reintento {attempt + 1}/{self.retries}"))
            if attempt < self.retries:
                self._sleep(wait if wait is not None else self.backoff_s * 2 ** attempt)
        raise TelegramError(self.redact(
            f"{method}: sin respuesta tras {self.retries + 1} intentos ({last})")) from None

    def send(self, chat_id, text, reply_markup=None, html=False):
        """Envía texto (plano, o HTML si `html`), partido en trozos. Los botones van en el último."""
        parts = split_message(text)
        ids = []
        for i, part in enumerate(parts):
            payload = {"chat_id": chat_id, "text": part}
            if html:
                payload["parse_mode"] = "HTML"
            if reply_markup and i == len(parts) - 1:
                payload["reply_markup"] = reply_markup
            ids.append((self.call("sendMessage", payload) or {}).get("message_id"))
        return ids


# ---------- Inbox (SQLite) ----------

class Inbox:
    """Offset del sondeo, órdenes y respuestas recibidas y cola de salida, en la base de estado.

    Cada operación abre su propia conexión: lo usan a la vez el hilo de sondeo y el bucle."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS tg_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS tg_inbox (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL,
                    payload TEXT NOT NULL, handled INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS tg_outbox (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, method TEXT NOT NULL, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS tg_skips (
                    qid INTEGER PRIMARY KEY, step_id TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS tg_lock (
                    id INTEGER PRIMARY KEY CHECK (id = 1), owner TEXT NOT NULL, pid INTEGER NOT NULL,
                    host TEXT NOT NULL, beat REAL NOT NULL);
            """)

    def _db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return _Tx(db)

    def get_offset(self):
        with self._db() as db:
            row = db.execute("SELECT value FROM tg_meta WHERE key = 'offset'").fetchone()
        return int(row["value"]) if row else None

    def save_batch(self, offset, items):
        """Guarda las novedades y el nuevo offset en una sola transacción: no se pierde ni se repite."""
        with self._db() as db:
            for kind, payload in items:
                db.execute("INSERT INTO tg_inbox (kind, payload) VALUES (?, ?)",
                           (kind, json.dumps(payload, ensure_ascii=False)))
            db.execute("INSERT INTO tg_meta (key, value) VALUES ('offset', ?) "
                       "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (str(offset),))

    def pending(self, after_id=0, kinds=None):
        with self._db() as db:
            rows = db.execute("SELECT id, kind, payload FROM tg_inbox WHERE handled = 0 AND id > ? "
                              "ORDER BY id", (after_id,)).fetchall()
        return [dict(r) for r in rows if kinds is None or r["kind"] in kinds]

    def handle(self, row_id):
        with self._db() as db:
            db.execute("UPDATE tg_inbox SET handled = 1 WHERE id = ?", (row_id,))

    def last_id(self):
        with self._db() as db:
            return db.execute("SELECT COALESCE(MAX(id), 0) AS m FROM tg_inbox").fetchone()["m"]

    def next_qid(self):
        with self._db() as db:
            db.execute("INSERT INTO tg_meta (key, value) VALUES ('qid', '1') "
                       "ON CONFLICT(key) DO UPDATE SET value = CAST(value AS INTEGER) + 1")
            return int(db.execute("SELECT value FROM tg_meta WHERE key = 'qid'").fetchone()["value"])

    # --- confirmaciones de /skip pendientes ---
    def skip_add(self, qid, step_id):
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO tg_skips (qid, step_id) VALUES (?, ?)", (qid, step_id))

    def skip_pop(self, qid):
        """Paso de la confirmación `qid` (y la borra), o None si ya no está activa."""
        with self._db() as db:
            row = db.execute("SELECT step_id FROM tg_skips WHERE qid = ?", (qid,)).fetchone()
            db.execute("DELETE FROM tg_skips WHERE qid = ?", (qid,))
        return row["step_id"] if row else None

    # --- lock: un solo proceso sondea Telegram ---
    def lock_holder(self):
        with self._db() as db:
            row = db.execute("SELECT owner, pid, host, beat FROM tg_lock WHERE id = 1").fetchone()
        return dict(row) if row else None

    @staticmethod
    def _lock_stale(holder, host, lease_s, t):
        age = t - holder["beat"]
        if holder["host"] == host:  # mismo equipo: manda que el proceso exista (reinicio rápido tras un corte)
            return (not pid_alive(holder["pid"])) or age > lease_s * SAME_HOST_STALE
        return age > lease_s        # otro equipo: solo se sabe por el latido

    def lock_acquire(self, owner, pid=None, host=None, lease_s=120, now=time.time):
        """Toma el lock de sondeo. (True, anterior) si es nuestro; (False, titular) si lo tiene otro.

        Se hereda un lock caducado: de un proceso que ya no existe (mismo equipo) o sin latido
        reciente (otro equipo)."""
        pid = os.getpid() if pid is None else pid
        host = host or host_key()
        t = now()
        holder = self.lock_holder()
        if holder is None:
            try:
                with self._db() as db:
                    db.execute("INSERT INTO tg_lock (id, owner, pid, host, beat) VALUES (1, ?, ?, ?, ?)",
                               (owner, pid, host, t))
            except sqlite3.IntegrityError:  # otro proceso llegó antes
                return False, self.lock_holder()
            return True, None
        if holder["owner"] == owner:
            with self._db() as db:
                db.execute("UPDATE tg_lock SET pid = ?, host = ?, beat = ? WHERE owner = ?",
                           (pid, host, t, owner))
            return True, None
        if not self._lock_stale(holder, host, lease_s, t):
            return False, holder
        with self._db() as db:  # relevo atómico: solo gana si nadie lo ha tocado entre medias
            cur = db.execute("UPDATE tg_lock SET owner = ?, pid = ?, host = ?, beat = ? "
                             "WHERE owner = ? AND beat = ?", (owner, pid, host, t, holder["owner"], holder["beat"]))
            won = cur.rowcount == 1
        return (True, holder) if won else (False, self.lock_holder())

    def lock_refresh(self, owner, now=time.time):
        """Latido. False si el lock ya no es nuestro."""
        with self._db() as db:
            return db.execute("UPDATE tg_lock SET beat = ? WHERE owner = ?", (now(), owner)).rowcount == 1

    def lock_release(self, owner):
        with self._db() as db:
            db.execute("DELETE FROM tg_lock WHERE owner = ?", (owner,))

    def outbox_add(self, method, payload):
        with self._db() as db:
            db.execute("INSERT INTO tg_outbox (method, payload) VALUES (?, ?)",
                       (method, json.dumps(payload, ensure_ascii=False)))
            db.execute("DELETE FROM tg_outbox WHERE id NOT IN "
                       "(SELECT id FROM tg_outbox ORDER BY id DESC LIMIT ?)", (OUTBOX_MAX,))

    def outbox_all(self):
        with self._db() as db:
            return [dict(r) for r in db.execute("SELECT id, method, payload FROM tg_outbox ORDER BY id")]

    def outbox_pop(self, row_id):
        with self._db() as db:
            db.execute("DELETE FROM tg_outbox WHERE id = ?", (row_id,))


class _Tx:
    """Conexión que confirma al salir sin error y siempre se cierra."""

    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self.db

    def __exit__(self, exc_type, *_):
        try:
            if exc_type is None:
                self.db.commit()
            else:
                self.db.rollback()
        finally:
            self.db.close()


# ---------- Poller ----------

def _chat_of(update):
    """(chat_id, nombre) del chat de un update de mensaje o de botón; (None, '') si no es de esos."""
    if "message" in update:
        chat = update["message"].get("chat") or {}
        who = chat.get("first_name") or chat.get("title") or chat.get("username") or ""
        return chat.get("id"), who
    if "callback_query" in update:
        cq = update["callback_query"]
        chat = (cq.get("message") or {}).get("chat") or {}
        who = (cq.get("from") or {}).get("first_name") or ""
        return chat.get("id", (cq.get("from") or {}).get("id")), who
    return None, ""


class Poller:
    def __init__(self, api, inbox, chat_id, reader, long_poll_s=25, log=None, lock_lease_s=120,
                 now=datetime.now):
        self.api, self.inbox, self.chat_id, self.reader = api, inbox, str(chat_id), reader
        self.now = now
        self.long_poll_s = long_poll_s
        self.log = log or _stderr_log
        self.lock_lease_s = lock_lease_s
        self.owner = f"{os.getpid()}-{uuid.uuid4().hex[:8]}"
        self.holder = None  # quién tiene el lock si `start` lo encontró ocupado
        self._stop, self._thread, self._failed = threading.Event(), None, False

    # --- una vuelta ---
    def poll_once(self):
        """Pide novedades, las guarda junto al offset y contesta lo inmediato. Devuelve cuántas
        eran de tu chat. Un fallo de red se anota y devuelve 0 sin tocar el offset."""
        offset = self.inbox.get_offset()
        params = {"timeout": self.long_poll_s, "allowed_updates": ["message", "callback_query"]}
        if offset:
            params["offset"] = offset
        self._failed = False
        try:
            updates = self.api.call("getUpdates", params, timeout=self.long_poll_s)
        except TelegramError as e:
            self._failed = True
            self.log(f"el sondeo falló: {e}")
            return 0
        if offset is None:  # primer arranque: lo anterior es historia, no órdenes
            self.inbox.save_batch(max((u["update_id"] for u in updates), default=-1) + 1, [])
            return 0
        items, actions = [], []
        for u in updates:
            chat, _ = _chat_of(u)
            if chat is None or str(chat) != self.chat_id:
                continue  # otro chat: se ignora sin responder
            self._classify(u, items, actions)
        new_offset = max((u["update_id"] for u in updates), default=offset - 1) + 1
        self.inbox.save_batch(new_offset if updates else (offset or 0), items)
        for act in actions:
            act()
        return len(items) + sum(1 for a in actions if getattr(a, "immediate", False))

    def _classify(self, update, items, actions):
        if "callback_query" in update:
            cq = update["callback_query"]
            items.append(("callback", {"data": cq.get("data", ""), "id": cq.get("id"),
                                       "message_id": (cq.get("message") or {}).get("message_id")}))
            actions.append(lambda cid=cq.get("id"): self._answer_callback(cid))
            return
        text = (update.get("message") or {}).get("text")
        if not text:
            return
        if not text.startswith("/"):
            items.append(("text", {"text": text}))
            return
        head, _, args = text[1:].partition(" ")
        name, args = head.split("@")[0].lower(), args.strip()
        if name in QUEUED:
            items.append(("command", {"name": name, "args": args}))
            actions.append(lambda n=name, a=args: self._reply(f"Recibido: /{n} {a}".rstrip() +
                                                              ". Se aplica al terminar la etapa en curso."))
        elif name in READ_ONLY:
            act = (lambda n=name, a=args: self._answer_read_only(n, a))
            act.immediate = True
            actions.append(act)
        elif name in ("help", "start"):
            actions.append(lambda: self._reply(HELP))
        else:
            actions.append(lambda n=name: self._reply(f"Comando desconocido: /{n}.\n{HELP}"))

    def _answer_callback(self, callback_id):
        try:
            self.api.call("answerCallbackQuery", {"callback_query_id": callback_id})
        except TelegramError as e:
            self.log(f"no se pudo quitar el reloj del botón: {e}")

    def _answer_read_only(self, name, args):
        try:
            if name == "status":
                text = self.reader.status()
            elif name == "budget":
                text = self.reader.budget()
            elif name == "credit":
                text = self.reader.credit(args)
            else:
                step = args.split()[0] if args.split() else ""
                text = self.reader.log(step) if step else "Uso: /log F3-6"
        except Exception as e:  # base bloqueada u otro fallo de lectura: el hilo no muere
            text = f"No pude leer el dato: {type(e).__name__}"
        self._reply(text)

    def maybe_summary(self):
        """Envía el resumen diario cuando el lector dice que toca (hora de config.yaml, una vez al día)."""
        fn = getattr(self.reader, "summary_if_due", None)
        if fn is None:
            return
        try:
            text = fn(self.now())
        except Exception as e:  # base bloqueada u otro fallo: el hilo no muere
            self.log(f"no se pudo preparar el resumen diario: {type(e).__name__}")
            return
        if text:
            self._reply(text)

    def _reply(self, text):
        """Contesta al chat; si Telegram no responde, lo deja en la cola de salida."""
        for part in split_message(text):
            payload = {"chat_id": self.chat_id, "text": part}
            try:
                self.api.call("sendMessage", payload)
            except TelegramError as e:
                self.log(f"respuesta aplazada: {e}")
                self.inbox.outbox_add("sendMessage", payload)

    # --- hilo ---
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self):
        """Arranca el hilo si nadie más sondea (lock en SQLite). Devuelve False si lo tiene otro proceso."""
        if self.running():
            return True
        ok, holder = self.inbox.lock_acquire(self.owner, lease_s=self.lock_lease_s)
        if not ok:
            self.holder = holder
            pid = (holder or {}).get("pid", "?")
            self.log(f"otro proceso (pid {pid}) ya está sondeando Telegram: este no sondeará")
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="telegram-poller", daemon=True)
        self._thread.start()
        return True

    def _run(self):
        while not self._stop.is_set():
            if not self.inbox.lock_refresh(self.owner):
                self.log("el lock de sondeo lo tiene ahora otro proceso: este deja de sondear")
                return
            try:
                self.poll_once()
            except Exception as e:  # nada debe matar el hilo
                self._failed = True
                self.log(f"error en el sondeo: {type(e).__name__}")
            self.maybe_summary()
            if self._failed:
                self._stop.wait(1.0)

    def stop(self):
        self._stop.set()
        t = self._thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=self.long_poll_s + self.api.timeout_s + 5)
        self._thread = None
        self.inbox.lock_release(self.owner)


# ---------- TelegramChannel ----------

class TelegramChannel(Channel):
    listens = True

    def __init__(self, api, inbox, chat_id, poller=None, poll_interval_s=5, sleep=time.sleep,
                 clock=time.monotonic):
        self.api, self.inbox, self.chat_id, self.poller = api, inbox, chat_id, poller
        self.poll_interval_s, self._sleep, self._clock = poll_interval_s, sleep, clock
        self.ctl = None
        self._asking = False
        self._pause_requested = False
        self._stop_requested = False

    def stop_requested(self):
        return self._stop_requested

    @classmethod
    def from_config(cls, cfg, root, db_path, reader, sleep=time.sleep, log=None):
        """Canal con token y chat de .env (las variables de entorno mandan sobre el fichero)."""
        tcfg = cfg.get("telegram", {})
        env_file = Path(root) / cfg.get("paths", {}).get("env", ".env")
        env = {**load_env(env_file), **{k: os.environ[k] for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")
                                        if os.environ.get(k)}}
        if not env.get("TELEGRAM_BOT_TOKEN"):
            raise TelegramError(f"Falta TELEGRAM_BOT_TOKEN en {env_file}: crea el bot con @BotFather "
                                "y pon el token ahí.")
        if not env.get("TELEGRAM_CHAT_ID"):
            raise TelegramError(f"Falta TELEGRAM_CHAT_ID en {env_file}: escribe un mensaje al bot y "
                                "ejecuta `python -m mas telegram-setup`.")
        api = Api(env["TELEGRAM_BOT_TOKEN"], base=tcfg.get("api_base", DEFAULT_BASE), sleep=sleep, log=log)
        inbox = Inbox(db_path)
        poller = Poller(api, inbox, env["TELEGRAM_CHAT_ID"], reader, long_poll_s=tcfg.get("long_poll_s", 25),
                        log=log, lock_lease_s=tcfg.get("lock_lease_s", 120))
        return cls(api, inbox, env["TELEGRAM_CHAT_ID"], poller=poller,
                   poll_interval_s=tcfg.get("poll_interval_s", 5), sleep=sleep)

    def attach(self, ctl):
        self.ctl = ctl

    def start(self):
        """Arranca el sondeo. Si otro proceso ya sondea, avisa (log y Telegram) y devuelve False."""
        if not self.poller or self.poller.start():
            return True
        pid = (self.poller.holder or {}).get("pid", "?")
        msg = (f"Otro proceso (pid {pid}) ya está sondeando Telegram: este no recibirá órdenes ni "
               "respuestas. Para el otro o espera a que termine.")
        self.api.log(msg)
        self.notify(msg)
        return False

    def close(self):
        if self.poller:
            self.poller.stop()

    # --- salida: cola en SQLite; si Telegram no responde, el bucle sigue y se reintenta luego ---
    def _enqueue(self, text, markup=None):
        parts = split_message(text)
        for i, part in enumerate(parts):
            payload = {"chat_id": self.chat_id, "text": part}
            if markup and i == len(parts) - 1:
                payload["reply_markup"] = markup
            self.inbox.outbox_add("sendMessage", payload)

    def flush(self):
        for row in self.inbox.outbox_all():
            try:
                self.api.call(row["method"], json.loads(row["payload"]))
            except TelegramError as e:
                self.api.log(f"envío aplazado: {e}")
                return False
            self.inbox.outbox_pop(row["id"])
        return True

    def notify(self, text):
        self._enqueue(text)
        self.flush()

    # --- órdenes ---
    def _reply(self, text):
        self.notify(text)

    def _apply_commands(self):
        """Aplica las órdenes en cola (una sola vez cada una). Devuelve los nombres aplicados."""
        applied = []
        for row in self.inbox.pending(kinds=("command", "callback")):
            if row["kind"] == "callback":
                payload = json.loads(row["payload"])
                m = SKIP_CB.match(payload.get("data", ""))
                if not m:
                    continue  # respuesta a una pregunta: la recoge _wait
                self.inbox.handle(row["id"])
                if self._skip_answer(int(m.group(1)), m.group(2) == "YES", payload.get("message_id")):
                    applied.append("skip")
                continue
            self.inbox.handle(row["id"])
            cmd = json.loads(row["payload"])
            name, args = cmd["name"], cmd["args"]
            if name == "stop":
                self._stop_requested = True
                self._reply("Parando: termino la etapa en curso y salgo.")
                applied.append("stop")
                continue
            if self.ctl is None:
                self._reply(f"/{name} recibida, pero no hay un bucle en marcha (sin bucle).")
                continue
            try:
                if name == "pause":
                    self._reply(self.ctl.request_pause())
                    self._pause_requested = True
                elif name == "resume":
                    self._reply(self.ctl.request_resume())
                elif name == "skip":
                    if not STEP_RE.match(args):
                        self._reply("Uso: /skip F3-6")
                        continue
                    if self.ctl.step_status(args) in (None, "done", "skipped"):
                        self._reply(self.ctl.skip(args))  # no hay nada que confirmar: solo explica
                        continue
                    self._ask_skip(args)
                    continue
                elif name == "retry":
                    if args and not STEP_RE.match(args):
                        self._reply("Uso: /retry [F3-6]")
                        continue
                    self._reply(self.ctl.retry(args or None))
                elif name == "revisar":
                    step_id, _, comment = args.partition(" ")
                    if not STEP_RE.match(step_id) or not comment.strip():
                        self._reply("Uso: /revisar F3-6 lo que no te gusta")
                        continue
                    self._reply(self.ctl.reopen(step_id, comment.strip()))
            except Exception as e:
                self._reply(f"No pude aplicar /{name}: {type(e).__name__}: {e}")
                continue
            applied.append(name)
        return applied

    def _ask_skip(self, step_id):
        """Pide confirmación con botones antes de saltar un paso y lista lo que depende de él."""
        deps = getattr(self.ctl, "dependents", lambda s: [])(step_id)
        qid = self.inbox.next_qid()
        self.inbox.skip_add(qid, step_id)
        tail = (f"Dependen de él ({len(deps)}): {', '.join(deps)}.\nSe ejecutarán sin ese trabajo."
                if deps else "Ningún paso depende de él.")
        text = (f"¿Saltar {step_id}? Se marcará como saltado (no hecho) y el PR de la fase lo listará.\n{tail}")
        markup = {"inline_keyboard": [[{"text": "Saltar", "callback_data": f"s{qid}:YES"}],
                                      [{"text": "Cancelar", "callback_data": f"s{qid}:NO"}]]}
        self._enqueue(text, markup)
        self.flush()

    def _skip_answer(self, qid, yes, message_id):
        """Respuesta a la confirmación de /skip. True si se saltó el paso."""
        step_id = self.inbox.skip_pop(qid)
        self._clear_buttons(message_id)
        if step_id is None:
            self._reply("Esa confirmación ya no está activa.")
            return False
        if not yes:
            self._reply(f"Cancelado: {step_id} no se salta.")
            return False
        if self.ctl is None:
            self._reply("Orden recibida, pero no hay un bucle en marcha (sin bucle).")
            return False
        try:
            self._reply(self.ctl.skip(step_id))
        except Exception as e:
            self._reply(f"No pude aplicar /skip: {type(e).__name__}: {e}")
            return False
        return True

    def _discard_strays(self):
        """Respuestas que nadie espera: se descartan, y al texto suelto se le avisa."""
        if self._asking:
            return
        for row in self.inbox.pending(kinds=("callback", "text")):
            if row["kind"] == "callback" and SKIP_CB.match(json.loads(row["payload"]).get("data", "")):
                continue  # confirmación de /skip: la aplica _apply_commands
            self.inbox.handle(row["id"])
            if row["kind"] == "text":
                self._reply("No hay ninguna pregunta pendiente.")
            else:
                self._stale(json.loads(row["payload"]))

    def pump(self):
        """Entre etapas del bucle: reintenta lo pendiente de enviar y aplica las órdenes recibidas."""
        self.flush()
        self._apply_commands()
        self._discard_strays()

    def idle(self, outcome):
        """El bucle se ha parado (bloqueado o en pausa): espera a /resume, /retry o /skip."""
        while True:
            self.flush()
            applied = self._apply_commands()
            self._discard_strays()
            if self._stop_requested:
                return False
            if any(n in CHANGING for n in applied):
                return True
            self._sleep(self.poll_interval_s)

    def listen(self, stop=None):
        """Escucha órdenes sin ejecutar pasos (`telegram-listen`): /status, /budget, /log y las
        que se aplican entre etapas. Sigue hasta `stop.set()` o Ctrl+C (KeyboardInterrupt)."""
        while (stop is None or not stop.is_set()) and not self._stop_requested:  # /stop también sale
            self.pump()
            self._sleep(self.poll_interval_s)

    # --- preguntas ---
    def _wait(self, qid, since, on_text, done=None, on_callback=None, deadline=None):
        """Espera la respuesta a la pregunta `qid`. Devuelve ("callback", valor), ("text", valor) o None
        si el usuario pide pausa. `done()` permite terminar por otra vía (p. ej. /skip de un manual)."""
        self._asking, self._pause_requested = True, False
        try:
            while True:
                self.flush()
                self._apply_commands()
                if done and done():
                    return "done", None
                if self._pause_requested or self._stop_requested:
                    return None
                if deadline is not None and self._clock() >= deadline:
                    return "timeout", None
                for row in self.inbox.pending(after_id=since, kinds=("callback", "text")):
                    payload = json.loads(row["payload"])
                    if row["kind"] == "callback" and SKIP_CB.match(payload.get("data", "")):
                        continue  # confirmación de /skip: no es la respuesta a esta pregunta
                    self.inbox.handle(row["id"])
                    if row["kind"] == "callback":
                        m = re.match(rf"^q{qid}:(.+)$", payload.get("data", ""))
                        if m:
                            res = on_callback(m.group(1)) if on_callback else ("callback", m.group(1))
                            if res is None:
                                continue
                            self._clear_buttons(payload.get("message_id"))
                            return res
                        self._stale(payload)
                    else:
                        hit = on_text(payload["text"])
                        if hit is not None:
                            return "text", hit
                self._sleep(self.poll_interval_s)
        finally:
            self._asking = False

    def _stale(self, payload):
        """Pulsación de una pregunta que ya nadie espera: se explica y se quitan los botones."""
        if re.match(r"^q\d+:", payload.get("data", "")):
            self._clear_buttons(payload.get("message_id"))
            self._reply("Esa pregunta ya no está activa.")

    def _clear_buttons(self, message_id):
        if message_id is None:
            return
        try:
            self.api.call("editMessageReplyMarkup", {"chat_id": self.chat_id, "message_id": message_id,
                                                     "reply_markup": {"inline_keyboard": []}})
        except TelegramError as e:
            self.api.log(f"no se pudieron quitar los botones: {e}")

    def _ask_message(self, text, buttons, qid):
        markup = {"inline_keyboard": [[{"text": label[:64], "callback_data": f"q{qid}:{data}"}]
                                      for data, label in buttons]}
        since = self.inbox.last_id()
        self._enqueue(text, markup)
        return since

    def ask(self, step_id, question, options):
        qid = self.inbox.next_qid()
        body = f"{step_id} · pregunta\n{question}\n\n" + "\n".join(f"{l}: {t}" for l, t in options)
        since = self._ask_message(body, [(l, f"{l}: {t}") for l, t in options], qid)
        result = self._wait(qid, since, on_text=lambda t: t)
        return result[1] if result else None

    def decide(self, step_id, q, default_after_min=None):
        """Pregunta con el formato fijo: botones de las opciones (la recomendada primero), «Ver detalles» y
        «Pausar». Sin respuesta en `default_after_min` aplica la recomendada y avisa en una línea."""
        qid = self.inbox.next_qid()
        text, buttons = questions.render(q, step_id)
        since = self._ask_message(text, buttons + [(DETAILS, "Ver detalles"), (PAUSE, "Pausar")], qid)
        deadline = self._clock() + default_after_min * 60 if default_after_min else None

        def on_callback(value):
            if value == DETAILS:
                self._reply(questions.details_text(q, step_id))
                return None  # sigue esperando
            if value == PAUSE:
                return ("pause", None)
            return ("callback", value.upper()) if q.option(value) else None
        def reopened():  # /revisar durante la espera: el bucle cancela la pregunta y replanifica
            return getattr(self.ctl, "was_reopened", lambda s: False)(step_id)
        result = self._wait(qid, since, on_text=lambda t: t, on_callback=on_callback, deadline=deadline,
                            done=reopened)
        if result is None or result[0] == "pause":
            return None, None
        kind, value = result
        if kind == "done":
            return None, "reopened"
        if kind == "timeout":
            rec = q.option(q.recommended)
            self.notify(f"{step_id}: sin respuesta en {default_after_min} min; apliqué la recomendada: {rec.text}.")
            return q.recommended, "default"
        return value, ("text" if kind == "text" else "user")

    def approve(self, step_id, text, review=None):
        qid = self.inbox.next_qid()
        head = f"{step_id} · plan para aprobar\n"
        if review:  # veredicto del revisor de planes, encima del plan
            head += f"Revisor de plan: {review['verdict']}\n" + "".join(f"- {p}\n" for p in review["points"]) + "\n"
            buttons = [("OK", "Aprobar"), ("SUG", "Revisar con lo sugerido"), ("OWN", "Revisar con mi texto")]
        else:
            buttons = [("OK", "OK, adelante"), ("NO", "Rechazar")]
        since = self._ask_message(head + text, buttons, qid)

        def on_text(t):
            low = t.strip().lower()
            return True if low in YES else False if low in NO else None
        def reopened():  # /revisar durante la espera: el bucle replanifica, el plan que se enseñó ya no vale
            return getattr(self.ctl, "was_reopened", lambda s: False)(step_id)
        result = self._wait(qid, since, on_text, done=reopened)
        if result is None:
            return False
        kind, value = result
        if kind == "done":
            return False
        if kind == "callback" and value == "SUG":
            return "revise", (review or {}).get("suggested", "")
        if kind == "callback" and value == "OWN":
            self._reply("Escribe qué quieres cambiar en el plan (se lo paso al planificador).")
            own = self._wait(qid, self.inbox.last_id(), on_text=lambda t: t if t.strip() else None, done=reopened)
            if own is None or own[0] != "text":
                return False
            return "revise", own[1].strip()
        return value if kind == "text" else value == "OK"

    def wait_manual(self, step_id):
        qid = self.inbox.next_qid()
        since = self._ask_message(
            f"Paso manual {step_id}: cuando lo termines pulsa Hecho (o escribe /skip {step_id}).",
            [("DONE", "Hecho")], qid)

        def reopened():  # /revisar durante la espera: se cancela, el bucle decide qué hacer
            return getattr(self.ctl, "was_reopened", lambda s: False)(step_id)

        def is_done():
            return self.ctl is not None and (self.ctl.step_status(step_id) in ("done", "skipped") or reopened())
        if is_done():
            return not reopened()
        result = self._wait(qid, since,
                            on_text=lambda t: True if t.strip().lower() in ("hecho", "listo", "done") else None,
                            done=is_done)
        return result is not None and not reopened()


# ---------- telegram-setup ----------

def setup_chat_id(api, env_path, print_fn=print):
    """Lee getUpdates (sin confirmarlos), muestra el chat del último mensaje y lo guarda en .env."""
    me = api.call("getMe")
    handle = f"@{me.get('username', '?')}"
    updates = api.call("getUpdates", {"timeout": 0, "limit": 100,
                                      "allowed_updates": ["message", "callback_query"]})
    chats = [(c, w) for c, w in map(_chat_of, updates) if c is not None]
    if not chats:
        print_fn(f"No hay mensajes todavía. Abre Telegram, escribe cualquier mensaje a {handle} y repite este comando.")
        raise TelegramError(f"no hay ningún mensaje para {handle}: escríbele uno y vuelve a ejecutar")
    chat_id, name = str(chats[-1][0]), chats[-1][1]
    save_env_var(env_path, "TELEGRAM_CHAT_ID", chat_id)
    print_fn(f"Bot {handle}. Último mensaje de {name or 'desconocido'}: chat ID {chat_id}.")
    print_fn(f"Guardado como TELEGRAM_CHAT_ID en {env_path}.")
    return chat_id, name
