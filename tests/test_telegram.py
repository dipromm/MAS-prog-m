"""TelegramChannel, Api, sondeo y .env contra un servidor HTTP falso (nunca Telegram real)."""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from fake_telegram import CHAT, TOKEN, FakeTelegram
from mas import telegram as tg
from mas.channel import Channel

OPTIONS = [("A", "uno"), ("B", "dos"), ("C", "lo decido yo, pausa")]


@pytest.fixture
def fake():
    f = FakeTelegram().start()
    yield f
    f.stop()


class Reader:
    def status(self):
        return "ESTADO: fase F1"

    def budget(self):
        return "PRESUPUESTO: $1.00"

    def log(self, step_id):
        return f"REGISTRO de {step_id}"

    def credit(self, arg):
        return f"CRÉDITO[{arg}]"

    def __init__(self):
        self.summaries = []

    def summary_if_due(self, now):
        return self.summaries.pop(0) if self.summaries else None


class Ctl:
    """Controlador de pega: guarda lo que el canal le pide al bucle."""

    def __init__(self):
        self.calls, self.statuses, self.deps = [], {}, {}
        self.reopened = set()

    def request_pause(self):
        self.calls.append(("pause",))
        return "Pausa activada."

    def request_resume(self):
        self.calls.append(("resume",))
        return "Pausa quitada."

    def skip(self, step_id):
        self.calls.append(("skip", step_id))
        self.statuses[step_id] = "skipped"
        return f"{step_id} saltado."

    def retry(self, step_id=None):
        self.calls.append(("retry", step_id))
        return "2 pasos reencolados."

    def step_status(self, step_id):
        return self.statuses.get(step_id, "pending")

    def dependents(self, step_id):
        return self.deps.get(step_id, [])

    def was_reopened(self, step_id):
        return step_id in self.reopened

    def reopen(self, step_id, comment):
        self.calls.append(("reopen", step_id, comment))
        return f"{step_id} reabierto."


@pytest.fixture
def w(tmp_path, fake):
    logs, sleeps, script = [], [], []
    api = tg.Api(TOKEN, base=fake.url, sleep=sleeps.append, retries=3, backoff_s=1.0, log=logs.append)
    inbox = tg.Inbox(tmp_path / "state.db")
    poller = tg.Poller(api, inbox, CHAT, Reader(), long_poll_s=0, log=logs.append)
    poller.poll_once()  # primer arranque: fija el offset (descarta lo anterior)
    fake.requests.clear()

    def chan_sleep(s):
        assert len(script) < 100  # no es un bucle infinito
        sleeps.append(("chan", s))
        if script:
            script.pop(0)()

    chan = tg.TelegramChannel(api, inbox, CHAT, poller=poller, poll_interval_s=2, sleep=chan_sleep)
    ctl = Ctl()
    chan.attach(ctl)
    return SimpleNamespace(fake=fake, api=api, inbox=inbox, poller=poller, chan=chan, ctl=ctl,
                           logs=logs, sleeps=sleeps, script=script, db=tmp_path / "state.db")


def press_confirm(w, yes=True):
    """Pulsa Saltar (yes) o Cancelar en la última confirmación de /skip."""
    row = 0 if yes else 1
    data = w.fake.calls("sendMessage")[-1]["reply_markup"]["inline_keyboard"][row][0]["callback_data"]
    w.fake.add_callback(data)
    w.poller.poll_once()


def make_poller(w, **kw):
    api = tg.Api(TOKEN, base=w.fake.url, sleep=lambda s: None)
    return tg.Poller(api, tg.Inbox(w.db), CHAT, Reader(), long_poll_s=0, log=w.logs.append, **kw)


def button_data(fake, row=0):
    """Botón de la última pregunta enviada (los avisos sin botones, p. ej. «ya no está activa», se saltan)."""
    last = [c for c in fake.calls("sendMessage") if "reply_markup" in c][-1]
    return last["reply_markup"]["inline_keyboard"][row][0]["callback_data"]


# ---------- .env ----------

def test_load_env_parses_pairs_comments_quotes_and_export(tmp_path):
    f = tmp_path / ".env"
    f.write_text('# token\nTELEGRAM_BOT_TOKEN=abc:123\nexport TELEGRAM_CHAT_ID="42"\n\nOTRO = \'x y\'\nmal\n',
                 encoding="utf-8")
    assert tg.load_env(f) == {"TELEGRAM_BOT_TOKEN": "abc:123", "TELEGRAM_CHAT_ID": "42", "OTRO": "x y"}
    assert tg.load_env(tmp_path / "no-existe") == {}


def test_save_env_var_updates_in_place_or_appends(tmp_path):
    f = tmp_path / ".env"
    f.write_text("# c\nTELEGRAM_BOT_TOKEN=tok\nTELEGRAM_CHAT_ID=1\nOTRO=z\n", encoding="utf-8")
    tg.save_env_var(f, "TELEGRAM_CHAT_ID", "99")
    tg.save_env_var(f, "NUEVA", "v")
    assert f.read_text(encoding="utf-8") == "# c\nTELEGRAM_BOT_TOKEN=tok\nTELEGRAM_CHAT_ID=99\nOTRO=z\nNUEVA=v\n"
    new = tmp_path / "nuevo.env"
    tg.save_env_var(new, "A", "1")
    assert new.read_text(encoding="utf-8") == "A=1\n"


# ---------- partir mensajes ----------

def test_split_message_short_empty_and_exact_limit():
    assert tg.split_message("hola") == ["hola"]
    assert tg.split_message("") == []
    assert tg.split_message("x" * 4096) == ["x" * 4096]


def test_split_message_prefers_newlines_and_respects_limit():
    text = "\n".join(f"linea {i:04d} " + "y" * 90 for i in range(200))
    parts = tg.split_message(text)
    assert len(parts) > 1 and all(len(p) <= 4096 for p in parts)
    assert "\n".join(parts) == text
    assert all(not p.startswith("linea") or p.startswith("linea ") for p in parts)


def test_split_message_without_newlines_cuts_hard():
    parts = tg.split_message("z" * 10000)
    assert [len(p) for p in parts] == [4096, 4096, 1808] and "".join(parts) == "z" * 10000


# ---------- Api ----------

def test_api_call_posts_json_to_the_token_path(w):
    me = w.api.call("getMe")
    assert me["username"] == "mas_test_bot"
    assert w.fake.requests[0][0] == "getMe"


def test_api_retries_429_waiting_retry_after(w):
    w.fake.failures = [("status", 429, {"retry_after": 3})]
    w.api.call("getMe")
    assert w.sleeps == [3]


def test_api_retries_5xx_and_network_drops_with_backoff(w):
    w.fake.failures = [("status", 500), ("drop",), ("status", 500)]
    assert w.api.call("getMe")["id"] == 1
    assert w.sleeps == [1.0, 2.0, 4.0]


def test_api_gives_up_after_retries_without_leaking_the_token(w):
    w.fake.failures = [("drop",)] * 10
    with pytest.raises(tg.TelegramError) as e:
        w.api.call("getMe")
    assert len(w.fake.requests) == 4  # 1 + 3 reintentos
    assert TOKEN not in str(e.value) and "getMe" in str(e.value)
    assert e.value.__cause__ is None and e.value.__suppress_context__


def test_api_does_not_retry_client_errors(w):
    w.fake.failures = [("body", {"ok": False, "error_code": 400, "description": "Bad Request: chat not found"})]
    with pytest.raises(tg.TelegramError, match="chat not found"):
        w.api.call("sendMessage", {"chat_id": 1, "text": "x"})
    assert w.sleeps == [] and len(w.fake.requests) == 1


def test_api_wrong_token_is_unauthorized_and_redacted(fake):
    api = tg.Api("999:OTRO-TOKEN", base=fake.url, sleep=lambda s: None, retries=1)
    with pytest.raises(tg.TelegramError) as e:
        api.call("getMe")
    assert "Unauthorized" in str(e.value) and "OTRO-TOKEN" not in str(e.value)


def test_api_redacts_token_echoed_by_the_server(w):
    w.fake.failures = [("body", {"ok": False, "error_code": 400, "description": f"fallo con {TOKEN} dentro"})]
    with pytest.raises(tg.TelegramError) as e:
        w.api.call("sendMessage", {"chat_id": 1, "text": "x"})
    assert TOKEN not in str(e.value) and "***" in str(e.value)


def test_api_repr_and_attributes_hide_the_token(w):
    assert TOKEN not in repr(w.api) and TOKEN not in str(w.api)


def test_send_splits_long_text_and_puts_markup_on_the_last_chunk(w):
    text = "\n".join(["a" * 100] * 120)
    markup = {"inline_keyboard": [[{"text": "OK", "callback_data": "x"}]]}
    ids = w.api.send(CHAT, text, reply_markup=markup)
    sent = w.fake.calls("sendMessage")
    assert len(ids) == len(sent) >= 3 and all(len(p["text"]) <= 4096 for p in sent)
    assert "reply_markup" not in sent[0] and sent[-1]["reply_markup"] == markup


def test_send_is_plain_text_or_html_never_markdownv2(w):
    w.api.send(CHAT, "a_b*c [x](y)")
    w.api.send(CHAT, "<b>hola</b>", html=True)
    first, second = w.fake.calls("sendMessage")
    assert "parse_mode" not in first and second["parse_mode"] == "HTML"
    assert all(p.get("parse_mode") != "MarkdownV2" for p in w.fake.calls("sendMessage"))


# ---------- sondeo ----------

def test_first_start_discards_the_backlog_and_sets_the_offset(tmp_path, fake):
    fake.add_message("/pause")
    last = fake.add_message("/pause")
    api = tg.Api(TOKEN, base=fake.url, sleep=lambda s: None)
    inbox = tg.Inbox(tmp_path / "s.db")
    poller = tg.Poller(api, inbox, CHAT, Reader(), long_poll_s=0)
    assert inbox.get_offset() is None
    assert poller.poll_once() == 0
    assert inbox.get_offset() == last + 1 and inbox.pending() == [] and fake.calls("sendMessage") == []
    fake.add_message("/pause")
    assert poller.poll_once() == 1 and len(inbox.pending()) == 1


def test_offset_survives_a_restart_so_nothing_repeats_or_is_lost(w, tmp_path, fake):
    w.fake.add_message("/pause")
    w.fake.add_message("hola")
    assert w.poller.poll_once() == 2
    offset = w.inbox.get_offset()
    # reinicio: objetos nuevos sobre la misma base; el servidor sigue con lo no confirmado
    inbox2 = tg.Inbox(w.db)
    poller2 = tg.Poller(tg.Api(TOKEN, base=fake.url, sleep=lambda s: None), inbox2, CHAT, Reader(), long_poll_s=0)
    assert inbox2.get_offset() == offset
    assert poller2.poll_once() == 0
    assert fake.calls("getUpdates")[-1]["offset"] == offset
    fake.add_message("/resume")
    assert poller2.poll_once() == 1
    assert [json.loads(r["payload"])["name"] for r in inbox2.pending(kinds=("command",))] == ["pause", "resume"]


def test_offset_is_saved_atomically_with_the_updates(w, monkeypatch):
    w.fake.add_message("/pause")
    monkeypatch.setattr(w.inbox, "save_batch", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("caída")))
    with pytest.raises(RuntimeError):
        w.poller.poll_once()
    monkeypatch.undo()
    assert w.poller.poll_once() == 1  # no se perdió: el offset no avanzó


def test_other_chats_are_ignored_without_reply(w):
    w.fake.add_message("/pause", chat=999)
    w.fake.add_callback("q1:A", chat=999)
    w.fake.add_message("/status", chat=-100123)
    assert w.poller.poll_once() == 0
    assert w.inbox.pending() == [] and w.fake.calls("sendMessage") == []
    assert w.fake.calls("answerCallbackQuery") == []
    assert w.inbox.get_offset() > 100  # avanzó: no los vuelve a leer


def test_status_budget_and_log_are_answered_immediately(w):
    for t in ("/status", "/budget", "/log F1-2", "/log"):
        w.fake.add_message(t)
    w.poller.poll_once()
    texts = w.fake.sent_texts()
    assert texts[0] == "ESTADO: fase F1" and texts[1] == "PRESUPUESTO: $1.00"
    assert texts[2] == "REGISTRO de F1-2" and "Uso: /log" in texts[3]
    assert w.inbox.pending() == []  # no pasan por el bucle


def test_commands_with_bot_suffix_and_uppercase(w):
    w.fake.add_message("/Status@mas_test_bot")
    w.poller.poll_once()
    assert w.fake.sent_texts() == ["ESTADO: fase F1"]


def test_state_changing_commands_are_queued_for_the_loop(w):
    for t in ("/pause", "/resume", "/skip F1-2", "/retry", "/retry F1-3"):
        w.fake.add_message(t)
    w.poller.poll_once()
    rows = [json.loads(r["payload"]) for r in w.inbox.pending(kinds=("command",))]
    assert rows == [{"name": "pause", "args": ""}, {"name": "resume", "args": ""},
                    {"name": "skip", "args": "F1-2"}, {"name": "retry", "args": ""},
                    {"name": "retry", "args": "F1-3"}]
    assert all("Recibido" in t for t in w.fake.sent_texts()) and len(w.fake.sent_texts()) == 5


def test_unknown_command_and_help(w):
    w.fake.add_message("/nope")
    w.fake.add_message("/help")
    w.fake.add_message("/start")
    w.poller.poll_once()
    texts = w.fake.sent_texts()
    assert "desconocido" in texts[0].lower() and "/status" in texts[0]
    assert all(c in texts[1] for c in ("/pause", "/resume", "/skip", "/retry", "/log", "/budget", "/status"))
    assert texts[2] == texts[1]


def test_callbacks_and_text_are_stored_and_the_spinner_is_cleared(w):
    w.fake.add_callback("q1:A", message_id=7, cb_id="CB1")
    w.fake.add_message("respuesta libre")
    w.poller.poll_once()
    assert w.fake.calls("answerCallbackQuery") == [{"callback_query_id": "CB1"}]
    cb, txt = w.inbox.pending()
    assert (cb["kind"], json.loads(cb["payload"])["data"], json.loads(cb["payload"])["message_id"]) == ("callback", "q1:A", 7)
    assert (txt["kind"], json.loads(txt["payload"])["text"]) == ("text", "respuesta libre")


def test_poll_once_survives_network_failure_and_keeps_the_offset(w):
    before = w.inbox.get_offset()
    w.fake.failures = [("drop",)] * 4
    assert w.poller.poll_once() == 0
    assert w.inbox.get_offset() == before
    assert TOKEN not in " ".join(w.logs) and any("getUpdates" in l for l in w.logs)
    w.fake.add_message("/pause")
    assert w.poller.poll_once() == 1


def test_poller_thread_answers_while_the_loop_is_busy(w):
    w.poller.start()
    try:
        w.fake.add_message("/status")
        deadline = time.time() + 5
        while time.time() < deadline and "ESTADO: fase F1" not in w.fake.sent_texts():
            time.sleep(0.02)
        assert "ESTADO: fase F1" in w.fake.sent_texts()
        w.fake.failures = [("drop",)] * 4  # un corte de red no mata el hilo
        w.fake.add_message("/budget")
        deadline = time.time() + 8
        while time.time() < deadline and "PRESUPUESTO: $1.00" not in w.fake.sent_texts():
            time.sleep(0.02)
        assert "PRESUPUESTO: $1.00" in w.fake.sent_texts()
    finally:
        w.poller.stop()
    assert not w.poller.running()


def test_poller_thread_stop_is_idempotent(w):
    w.poller.stop()
    w.poller.start()
    w.poller.start()
    w.poller.stop()
    w.poller.stop()
    assert not w.poller.running()


# ---------- TelegramChannel: avisos ----------

def test_channel_is_a_channel(w):
    assert isinstance(w.chan, Channel)


def test_notify_sends_plain_text_to_the_chat(w):
    w.chan.notify("Fase F1 terminada")
    assert w.fake.calls("sendMessage") == [{"chat_id": CHAT, "text": "Fase F1 terminada"}]


def test_notify_splits_long_messages(w):
    w.chan.notify("\n".join(["b" * 99] * 150))
    sent = w.fake.sent_texts()
    assert len(sent) >= 4 and all(len(t) <= 4096 for t in sent)


def test_notify_never_raises_when_telegram_is_down_and_retries_later_in_order(w):
    w.fake.failures = [("drop",)] * 4
    w.chan.notify("primero")  # no lanza
    assert w.fake.sent_texts() == []
    w.chan.notify("segundo")  # ahora sí responde: salen los dos, en orden
    assert w.fake.sent_texts() == ["primero", "segundo"]
    assert w.inbox.outbox_all() == []


def test_outbox_survives_a_restart(w, tmp_path, fake):
    fake.failures = [("drop",)] * 4
    w.chan.notify("pendiente")
    assert len(w.inbox.outbox_all()) == 1
    api = tg.Api(TOKEN, base=fake.url, sleep=lambda s: None)
    chan2 = tg.TelegramChannel(api, tg.Inbox(w.db), CHAT, poll_interval_s=1, sleep=lambda s: None)
    chan2.pump()
    assert fake.sent_texts() == ["pendiente"]


def test_outbox_is_bounded(w):
    w.fake.failures = [("drop",)] * 4000
    for i in range(tg.OUTBOX_MAX + 20):
        w.chan.notify(f"m{i}")
    rows = w.inbox.outbox_all()
    assert len(rows) == tg.OUTBOX_MAX and json.loads(rows[-1]["payload"])["text"] == f"m{tg.OUTBOX_MAX + 19}"


# ---------- preguntas con botones ----------

def test_ask_sends_an_inline_keyboard_and_returns_the_pressed_letter(w):
    w.script.append(lambda: (w.fake.add_callback(button_data(w.fake, 1)), w.poller.poll_once()))
    assert w.chan.ask("F3-6", "¿Qué hago con el maná?", OPTIONS) == "B"
    sent = w.fake.calls("sendMessage")[0]
    assert "F3-6" in sent["text"] and "¿Qué hago con el maná?" in sent["text"]
    rows = sent["reply_markup"]["inline_keyboard"]
    assert [r[0]["text"][:2] for r in rows] == ["A:", "B:", "C:"] and "dos" in rows[1][0]["text"]
    assert all(len(r[0]["callback_data"].encode()) <= 64 for r in rows)
    assert w.fake.calls("editMessageReplyMarkup")  # los botones se quitan al responder


def test_ask_accepts_free_text(w):
    w.script.append(lambda: (w.fake.add_message("prefiere la de menos colores"), w.poller.poll_once()))
    assert w.chan.ask("F3-6", "¿Qué?", OPTIONS) == "prefiere la de menos colores"


def test_ask_ignores_stale_other_chat_and_older_answers(w):
    w.fake.add_callback("q999:A")        # de una pregunta anterior
    w.fake.add_message("texto viejo")    # anterior a la pregunta
    w.poller.poll_once()

    def late():
        w.fake.add_callback("q1:C", chat=999)             # otro chat: ni se guarda
        w.fake.add_callback("q777:A")                     # pregunta que no es esta
        w.poller.poll_once()
    w.script.append(late)
    w.script.append(lambda: (w.fake.add_callback(button_data(w.fake, 0)), w.poller.poll_once()))
    assert w.chan.ask("F1-1", "¿?", OPTIONS) == "A"


def test_ask_waits_with_the_configured_poll_interval(w):
    w.script += [lambda: None, lambda: None,
                 lambda: (w.fake.add_callback(button_data(w.fake, 0)), w.poller.poll_once())]
    w.chan.ask("F1-1", "¿?", OPTIONS)
    assert [s for tag, s in w.sleeps if tag == "chan"] == [2, 2, 2]


def test_ask_returns_none_when_the_user_pauses(w):
    w.script.append(lambda: (w.fake.add_message("/pause"), w.poller.poll_once()))
    assert w.chan.ask("F1-1", "¿?", OPTIONS) is None
    assert ("pause",) in w.ctl.calls


def test_ask_delivers_the_question_even_if_telegram_is_down_at_first(w):
    w.fake.failures = [("drop",)] * 4
    w.script.append(lambda: None)
    w.script.append(lambda: (w.fake.add_callback(button_data(w.fake, 0)), w.poller.poll_once()))
    assert w.chan.ask("F1-1", "¿?", OPTIONS) == "A"
    assert len(w.fake.calls("sendMessage")) == 1  # llegó una vez, en el reintento


def test_approve_sends_the_plan_with_ok_and_reject_buttons(w):
    w.script.append(lambda: (w.fake.add_callback(button_data(w.fake, 0)), w.poller.poll_once()))
    assert w.chan.approve("F2-2", "## Tests\n- uno") is True
    sent = w.fake.calls("sendMessage")[0]
    assert "F2-2" in sent["text"] and "## Tests" in sent["text"]
    labels = [b["text"] for row in sent["reply_markup"]["inline_keyboard"] for b in row]
    assert any("OK" in l for l in labels) and any("echaz" in l for l in labels)


def test_approve_reject_button_and_text_answers(w):
    w.script.append(lambda: (w.fake.add_callback(button_data(w.fake, 1)), w.poller.poll_once()))
    assert w.chan.approve("F2-2", "plan") is False
    w.script.append(lambda: (w.fake.add_message("Sí"), w.poller.poll_once()))
    assert w.chan.approve("F2-2", "plan") is True
    w.script.append(lambda: (w.fake.add_message("no"), w.poller.poll_once()))
    assert w.chan.approve("F2-2", "plan") is False


def test_approve_long_plan_is_split_with_buttons_on_the_last_part(w):
    w.script.append(lambda: (w.fake.add_callback(button_data(w.fake, 0)), w.poller.poll_once()))
    w.chan.approve("F2-2", "\n".join(["p" * 100] * 120))
    sent = w.fake.calls("sendMessage")
    assert len(sent) >= 3 and "reply_markup" in sent[-1] and "reply_markup" not in sent[0]


def test_approve_returns_false_when_the_user_pauses(w):
    w.script.append(lambda: (w.fake.add_message("/pause"), w.poller.poll_once()))
    assert w.chan.approve("F2-2", "plan") is False


def test_wait_manual_done_button(w):
    w.script.append(lambda: (w.fake.add_callback(button_data(w.fake, 0)), w.poller.poll_once()))
    assert w.chan.wait_manual("F1-0") is True
    assert "F1-0" in w.fake.sent_texts()[0]


def test_wait_manual_done_by_skip_command(w):
    w.script.append(lambda: (w.fake.add_message("/skip F1-0"), w.poller.poll_once()))
    w.script.append(lambda: press_confirm(w))
    assert w.chan.wait_manual("F1-0") is True and ("skip", "F1-0") in w.ctl.calls


def test_wait_manual_false_on_pause(w):
    w.script.append(lambda: (w.fake.add_message("/pause"), w.poller.poll_once()))
    assert w.chan.wait_manual("F1-0") is False


# ---------- órdenes entre etapas ----------

def test_pump_applies_queued_commands_and_reports_the_result(w):
    for t in ("/pause", "/resume", "/retry", "/retry F1-3"):
        w.fake.add_message(t)
    w.poller.poll_once()
    before = len(w.fake.sent_texts())
    w.chan.pump()
    assert w.ctl.calls == [("pause",), ("resume",), ("retry", None), ("retry", "F1-3")]
    replies = w.fake.sent_texts()[before:]
    assert replies == ["Pausa activada.", "Pausa quitada.", "2 pasos reencolados.", "2 pasos reencolados."]
    assert w.inbox.pending(kinds=("command",)) == []
    w.chan.pump()
    assert len(w.ctl.calls) == 4  # cada orden se aplica una sola vez


def test_pump_skip_without_id_explains_usage(w):
    w.fake.add_message("/skip")
    w.fake.add_message("/skip loquesea")
    w.poller.poll_once()
    w.chan.pump()
    assert w.ctl.calls == []
    assert sum("Uso: /skip" in t for t in w.fake.sent_texts()) == 2


def test_pump_answers_stray_text_when_no_question_is_pending(w):
    w.fake.add_message("hola?")
    w.fake.add_callback("q5:A")
    w.poller.poll_once()
    w.chan.pump()
    assert w.fake.sent_texts().count("No hay ninguna pregunta pendiente.") == 1
    assert w.inbox.pending() == []


def test_pump_without_controller_does_not_crash(w):
    chan = tg.TelegramChannel(w.api, w.inbox, CHAT, poller=w.poller, poll_interval_s=1, sleep=lambda s: None)
    w.fake.add_message("/pause")
    w.poller.poll_once()
    chan.pump()
    assert any("sin bucle" in t.lower() for t in w.fake.sent_texts())


def test_idle_waits_until_resume_or_retry_or_skip(w):
    w.script += [lambda: (w.fake.add_message("/pause"), w.poller.poll_once()),
                 lambda: (w.fake.add_message("/retry"), w.poller.poll_once())]
    assert w.chan.idle("blocked") is True
    assert w.ctl.calls == [("pause",), ("retry", None)]


def test_idle_resume_and_skip(w):
    w.script.append(lambda: (w.fake.add_message("/resume"), w.poller.poll_once()))
    assert w.chan.idle("paused") is True
    w.script += [lambda: (w.fake.add_message("/skip F1-1"), w.poller.poll_once()), lambda: press_confirm(w)]
    assert w.chan.idle("blocked") is True
    assert ("skip", "F1-1") in w.ctl.calls


def test_close_stops_the_poller(w):
    w.poller.start()
    w.chan.close()
    assert not w.poller.running()


# ---------- configuración y token ----------

def test_from_config_reads_env_and_builds_everything(tmp_path, fake):
    env = tmp_path / ".env"
    env.write_text(f"TELEGRAM_BOT_TOKEN={TOKEN}\nTELEGRAM_CHAT_ID={CHAT}\n", encoding="utf-8")
    cfg = {"paths": {"env": str(env)}, "telegram": {"api_base": fake.url, "poll_interval_s": 3, "long_poll_s": 0}}
    chan = tg.TelegramChannel.from_config(cfg, tmp_path, tmp_path / "s.db", reader=Reader(), sleep=lambda s: None)
    assert chan.chat_id == str(CHAT) and chan.poll_interval_s == 3
    chan.notify("hola")
    assert fake.sent_texts() == ["hola"]
    assert TOKEN not in repr(chan) and TOKEN not in repr(chan.api)


def test_from_config_environment_variables_override_env_file(tmp_path, fake, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("TELEGRAM_BOT_TOKEN=viejo\nTELEGRAM_CHAT_ID=1\n", encoding="utf-8")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", str(CHAT))
    cfg = {"paths": {"env": str(env)}, "telegram": {"api_base": fake.url}}
    chan = tg.TelegramChannel.from_config(cfg, tmp_path, tmp_path / "s.db", reader=Reader())
    chan.notify("x")
    assert fake.sent_texts() == ["x"]


@pytest.mark.parametrize("content, missing", [("", "TELEGRAM_BOT_TOKEN"), ("TELEGRAM_BOT_TOKEN=abc\n", "TELEGRAM_CHAT_ID"),
                                              ("TELEGRAM_CHAT_ID=5\n", "TELEGRAM_BOT_TOKEN")])
def test_from_config_missing_credentials_explains_and_hides_values(tmp_path, monkeypatch, content, missing):
    for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
        monkeypatch.delenv(k, raising=False)
    env = tmp_path / ".env"
    env.write_text(content, encoding="utf-8")
    with pytest.raises(tg.TelegramError) as e:
        tg.TelegramChannel.from_config({"paths": {"env": str(env)}}, tmp_path, tmp_path / "s.db", reader=Reader())
    assert missing in str(e.value) and "abc" not in str(e.value)
    if missing == "TELEGRAM_CHAT_ID":
        assert "telegram-setup" in str(e.value)


# ---------- telegram-setup ----------

def test_setup_saves_the_chat_id_of_the_last_message(tmp_path, fake):
    env = tmp_path / ".env"
    env.write_text(f"TELEGRAM_BOT_TOKEN={TOKEN}\n", encoding="utf-8")
    fake.add_message("hola", chat=111, name="Otra")
    fake.add_message("hola de nuevo", chat=777, name="Mario")
    out = []
    chat_id, name = tg.setup_chat_id(tg.Api(TOKEN, base=fake.url, sleep=lambda s: None), env, print_fn=out.append)
    assert (chat_id, name) == ("777", "Mario")
    assert tg.load_env(env) == {"TELEGRAM_BOT_TOKEN": TOKEN, "TELEGRAM_CHAT_ID": "777"}
    text = "\n".join(out)
    assert "777" in text and "mas_test_bot" in text and TOKEN not in text
    assert "offset" not in fake.calls("getUpdates")[0]  # no confirma nada: el sondeo normal los verá


def test_setup_understands_callback_updates_too(tmp_path, fake):
    env = tmp_path / ".env"
    env.write_text(f"TELEGRAM_BOT_TOKEN={TOKEN}\n", encoding="utf-8")
    fake.add_callback("x", chat=555)
    assert tg.setup_chat_id(tg.Api(TOKEN, base=fake.url, sleep=lambda s: None), env, print_fn=lambda s: None)[0] == "555"


def test_setup_without_messages_asks_to_write_to_the_bot(tmp_path, fake):
    env = tmp_path / ".env"
    env.write_text(f"TELEGRAM_BOT_TOKEN={TOKEN}\n", encoding="utf-8")
    out = []
    with pytest.raises(tg.TelegramError, match="mensaje"):
        tg.setup_chat_id(tg.Api(TOKEN, base=fake.url, sleep=lambda s: None), env, print_fn=out.append)
    assert "TELEGRAM_CHAT_ID" not in tg.load_env(env) and "@mas_test_bot" in "\n".join(out)


def test_setup_rewrites_an_existing_chat_id(tmp_path, fake):
    env = tmp_path / ".env"
    env.write_text(f"TELEGRAM_BOT_TOKEN={TOKEN}\nTELEGRAM_CHAT_ID=1\n", encoding="utf-8")
    fake.add_message("hola", chat=2)
    tg.setup_chat_id(tg.Api(TOKEN, base=fake.url, sleep=lambda s: None), env, print_fn=lambda s: None)
    assert tg.load_env(env)["TELEGRAM_CHAT_ID"] == "2"


# ---------- el token no se escapa ----------

def test_token_never_appears_in_logs_exceptions_or_ledger_even_when_everything_fails(w, tmp_path):
    (tmp_path / "ledger.csv").write_text("timestamp,step\n", encoding="utf-8")
    w.fake.failures = [("drop",)] * 40 + [("status", 500)] * 40
    errors = []
    for fn in (lambda: w.api.call("getMe"), lambda: w.api.send(CHAT, "x"),
               lambda: w.poller.poll_once(), lambda: w.chan.notify("x")):
        try:
            fn()
        except tg.TelegramError as e:
            errors.append(str(e))
    blob = "\n".join(errors + w.logs) + (tmp_path / "ledger.csv").read_text(encoding="utf-8")
    assert TOKEN not in blob and TOKEN.split(":")[1] not in blob


# ---------- listen: escuchar sin ejecutar pasos ----------

def test_listen_pumps_until_stopped(w):
    stop = threading.Event()
    w.script.append(lambda: (w.fake.add_message("/pause"), w.poller.poll_once()))
    w.script.append(stop.set)
    w.chan.listen(stop)
    assert ("pause",) in w.ctl.calls and any("Pausa activada" in t for t in w.fake.sent_texts())


def test_listen_without_stop_event_stops_on_keyboard_interrupt(w):
    def interrupt():
        raise KeyboardInterrupt
    w.script.append(interrupt)
    with pytest.raises(KeyboardInterrupt):
        w.chan.listen()


# ---------- /skip pide confirmación ----------

def test_skip_asks_for_confirmation_listing_dependents_and_does_not_skip_yet(w):
    w.ctl.deps["F1-2"] = ["F1-3", "F2-1"]
    w.fake.add_message("/skip F1-2")
    w.poller.poll_once()
    w.chan.pump()
    assert w.ctl.calls == []
    sent = w.fake.calls("sendMessage")[-1]
    assert "F1-2" in sent["text"] and "F1-3, F2-1" in sent["text"] and "no hecho" in sent["text"]
    rows = sent["reply_markup"]["inline_keyboard"]
    assert [r[0]["text"] for r in rows] == ["Saltar", "Cancelar"]
    assert all(len(r[0]["callback_data"].encode()) <= 64 for r in rows)


def test_skip_without_dependents_says_so(w):
    w.fake.add_message("/skip F1-2")
    w.poller.poll_once()
    w.chan.pump()
    assert "ningún paso depende" in w.fake.calls("sendMessage")[-1]["text"].lower()


def test_skip_confirmed_marks_it_skipped_once_and_clears_the_buttons(w):
    w.fake.add_message("/skip F1-2")
    w.poller.poll_once()
    w.chan.pump()
    press_confirm(w)
    w.chan.pump()
    assert w.ctl.calls == [("skip", "F1-2")]
    assert w.fake.sent_texts()[-1] == "F1-2 saltado."
    assert w.fake.calls("editMessageReplyMarkup")
    w.chan.pump()
    assert w.ctl.calls == [("skip", "F1-2")]


def test_skip_cancelled_does_nothing(w):
    w.fake.add_message("/skip F1-2")
    w.poller.poll_once()
    w.chan.pump()
    press_confirm(w, yes=False)
    w.chan.pump()
    assert w.ctl.calls == [] and "Cancelado" in w.fake.sent_texts()[-1]


def test_skip_of_done_unknown_or_skipped_step_needs_no_confirmation(w):
    w.ctl.statuses.update({"F1-1": "done", "F1-2": "skipped", "F9-9": None})
    for step in ("F1-1", "F1-2", "F9-9"):
        w.fake.add_message(f"/skip {step}")
    w.poller.poll_once()
    w.chan.pump()
    assert [c[1] for c in w.ctl.calls] == ["F1-1", "F1-2", "F9-9"]
    assert all("reply_markup" not in p for p in w.fake.calls("sendMessage")[-3:])


def test_stale_skip_confirmation_is_refused(w):
    w.fake.add_callback("s999:YES")
    w.poller.poll_once()
    w.chan.pump()
    assert w.ctl.calls == [] and "ya no está activa" in w.fake.sent_texts()[-1]


def test_skip_confirmation_works_while_a_question_is_pending(w):
    w.script += [
        lambda: (w.fake.add_message("/skip F1-1"), w.poller.poll_once()),
        lambda: press_confirm(w),
        lambda: (w.fake.add_callback(w.fake.calls("sendMessage")[0]["reply_markup"]["inline_keyboard"][0][0]
                                     ["callback_data"]), w.poller.poll_once()),
    ]
    assert w.chan.ask("F1-3", "¿?", OPTIONS) == "A"
    assert ("skip", "F1-1") in w.ctl.calls


def test_idle_does_not_leave_until_the_skip_is_confirmed(w):
    w.script += [lambda: (w.fake.add_message("/skip F1-1"), w.poller.poll_once()),
                 lambda: press_confirm(w, yes=False),
                 lambda: (w.fake.add_message("/retry"), w.poller.poll_once())]
    assert w.chan.idle("blocked") is True
    assert w.ctl.calls == [("retry", None)]


# ---------- un solo proceso sondea ----------

def test_first_poller_takes_the_lock_and_releases_it_on_stop(w):
    assert w.poller.start() is True
    holder = w.inbox.lock_holder()
    assert holder["pid"] == os.getpid() and holder["owner"] == w.poller.owner
    w.poller.stop()
    assert w.inbox.lock_holder() is None


def test_second_poller_does_not_poll_and_says_why(w):
    assert w.poller.start()
    try:
        second = make_poller(w)
        assert second.start() is False and not second.running()
        assert second.holder["pid"] == os.getpid()
        assert any("otro proceso" in l.lower() and str(os.getpid()) in l for l in w.logs)
    finally:
        w.poller.stop()


def test_channel_start_warns_in_log_and_telegram_when_another_process_polls(w):
    w.poller.start()
    try:
        poller2 = make_poller(w)
        chan2 = tg.TelegramChannel(w.api, tg.Inbox(w.db), CHAT, poller=poller2, poll_interval_s=1,
                                   sleep=lambda s: None)
        assert chan2.start() is False
        assert any("otro proceso" in t.lower() and str(os.getpid()) in t for t in w.fake.sent_texts())
        assert any("otro proceso" in l.lower() for l in w.logs)
    finally:
        w.poller.stop()
    assert chan2.start() is True
    chan2.close()


def test_channel_start_without_poller_is_fine(w):
    assert tg.TelegramChannel(w.api, w.inbox, CHAT).start() is True


def test_start_is_idempotent_for_the_owner(w):
    assert w.poller.start() and w.poller.start()
    w.poller.stop()


def test_lock_of_a_dead_process_is_taken_over_at_once(w):
    ok, _ = w.inbox.lock_acquire("fantasma", pid=99999999)
    assert ok
    second = make_poller(w)
    assert second.start() is True
    assert w.inbox.lock_holder()["owner"] == second.owner
    second.stop()


def test_lock_of_a_live_process_on_this_host_is_respected(w):
    w.inbox.lock_acquire("otro", pid=os.getpid())
    assert make_poller(w).start() is False


def test_lock_of_a_live_pid_with_an_ancient_heartbeat_is_taken_over(w):
    w.inbox.lock_acquire("otro", pid=os.getpid(), now=lambda: time.time() - 100000)  # pid reutilizado
    second = make_poller(w)
    assert second.start() is True
    second.stop()


def test_lock_of_another_host_expires_by_heartbeat(w):
    w.inbox.lock_acquire("remoto", pid=1, host="otra-maquina|linux")
    assert make_poller(w).start() is False
    w.inbox.lock_acquire("remoto", pid=1, host="otra-maquina|linux", now=lambda: time.time() - 1000)
    second = make_poller(w)
    assert second.start() is True
    second.stop()


def test_heartbeat_is_refreshed_and_losing_the_lock_stops_the_poller_without_deleting_it(w):
    assert w.poller.start()
    first = w.inbox.lock_holder()["beat"]
    deadline = time.time() + 5
    while time.time() < deadline and w.inbox.lock_holder()["beat"] <= first:
        time.sleep(0.02)
    assert w.inbox.lock_holder()["beat"] > first
    with w.inbox._db() as db:
        db.execute("UPDATE tg_lock SET owner = 'ladron'")
    deadline = time.time() + 5
    while time.time() < deadline and w.poller.running():
        time.sleep(0.02)
    assert not w.poller.running() and any("lock" in l.lower() for l in w.logs)
    w.poller.stop()
    assert w.inbox.lock_holder()["owner"] == "ladron"


def test_lock_between_real_processes_and_recovery_after_a_crash(w):
    from mas.runner import _kill_tree
    root = str(Path(__file__).resolve().parent.parent)
    code = ("import sys, time\nsys.path.insert(0, sys.argv[2])\nfrom mas.telegram import Inbox\n"
            "ok, _ = Inbox(sys.argv[1]).lock_acquire('hijo')\nprint('LOCKED' if ok else 'NO', flush=True)\n"
            "time.sleep(60)\n")
    proc = subprocess.Popen([sys.executable, "-c", code, str(w.db), root], stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout.readline().strip() == "LOCKED"
        assert make_poller(w).start() is False  # el hijo vive: no se sondea
        assert w.inbox.lock_holder()["owner"] == "hijo"
        _kill_tree(proc)  # se cae sin soltar el lock
        proc.wait(10)
        second = make_poller(w)
        assert second.start() is True  # su pid ya no existe: toma el relevo sin esperar
        second.stop()
    finally:
        if proc.poll() is None:
            _kill_tree(proc)


# ---------- /credit ----------

def test_credit_command_is_answered_immediately_through_the_reader(w):
    w.fake.add_message("/credit on")
    w.fake.add_message("/credit")
    w.poller.poll_once()
    assert w.fake.sent_texts() == ["CRÉDITO[on]", "CRÉDITO[]"]
    assert "/credit on" in tg.HELP


# ---------- decide: preguntas con formato fijo, "Ver detalles", "Pausar" y respuesta por defecto ----------

def make_question(**over):
    import yaml
    from mas import questions
    data = {"titulo": "Alcance del paso", "problema": "La ficha admite dos formas de hacerlo.",
            "por_que_importa": "Cada forma cambia lo que se entrega.", "motivo_para_preguntar": "cambia_alcance",
            "recomendada": "B",
            "opciones": [{"clave": "A", "texto": "Hacer lo mínimo", "consecuencia": "Se entrega lo que pide la ficha."},
                         {"clave": "B", "texto": "Hacer más", "consecuencia": "Se amplía el alcance del paso."}],
            "detalles": "mod.py y esquema JSON: detalle técnico libre."}
    data.update(over)
    return questions.parse(yaml.safe_dump(data, allow_unicode=True, sort_keys=False))


def rows(fake):
    return [r[0] for r in fake.calls("sendMessage")[0]["reply_markup"]["inline_keyboard"]]


def press(w, label_start):
    sent = w.fake.calls("sendMessage")[0]
    for r in sent["reply_markup"]["inline_keyboard"]:
        if r[0]["text"].startswith(label_start):
            w.fake.add_callback(r[0]["callback_data"])
            w.poller.poll_once()
            return
    raise AssertionError(label_start)


def test_decide_builds_message_and_buttons_only_from_the_question_fields(w):
    w.script.append(lambda: press(w, "Hacer más"))
    assert w.chan.decide("F1-2", make_question(), 30) == ("B", "user")
    sent = w.fake.calls("sendMessage")[0]
    lines = sent["text"].splitlines()
    assert lines[0] == "F1-2 · Alcance del paso" and lines[1] == "La ficha admite dos formas de hacerlo."
    assert lines[2].startswith("Recomiendo: Hacer más.")
    labels = [r["text"] for r in rows(w.fake)]
    assert labels == ["Hacer más (recomendada)", "Hacer lo mínimo", "Ver detalles", "Pausar"]
    assert "mod.py" not in sent["text"]  # el texto técnico solo sale con «Ver detalles»
    assert all(len(r["callback_data"].encode()) <= 64 for r in rows(w.fake))
    assert w.fake.calls("editMessageReplyMarkup")


def test_decide_ver_detalles_sends_the_technical_text_and_keeps_waiting(w):
    w.script.append(lambda: press(w, "Ver detalles"))
    w.script.append(lambda: press(w, "Hacer lo mínimo"))
    assert w.chan.decide("F1-2", make_question(), 30) == ("A", "user")
    texts = w.fake.sent_texts()
    assert any("mod.py y esquema JSON" in t and "F1-2" in t for t in texts[1:])


def test_decide_stops_waiting_when_the_step_is_reopened(w):
    w.script.append(lambda: w.ctl.reopened.add("F1-2"))  # /revisar durante la pregunta
    assert w.chan.decide("F1-2", make_question(), 30) == (None, "reopened")


def test_decide_ignores_a_reopen_of_another_step(w):
    w.script.append(lambda: w.ctl.reopened.add("F1-9"))
    w.script.append(lambda: press(w, "Hacer lo mínimo"))
    assert w.chan.decide("F1-2", make_question(), 30) == ("A", "user")


def test_wait_manual_returns_false_when_the_step_is_reopened(w):
    w.script.append(lambda: w.ctl.reopened.add("F1-0"))
    assert w.chan.wait_manual("F1-0") is False


def test_decide_pausar_returns_none(w):
    w.script.append(lambda: press(w, "Pausar"))
    assert w.chan.decide("F1-2", make_question(), 30) == (None, None)


def test_decide_free_text_is_returned_as_text(w):
    w.script.append(lambda: (w.fake.add_message("mejor lo dejamos así"), w.poller.poll_once()))
    assert w.chan.decide("F1-2", make_question(), 30) == ("mejor lo dejamos así", "text")


def test_decide_applies_the_recommended_after_the_configured_minutes_and_says_so_in_one_line(w):
    now = [1000.0]
    w.chan._clock = lambda: now[0]
    w.script += [lambda: now.__setitem__(0, now[0] + 29 * 60), lambda: now.__setitem__(0, now[0] + 2 * 60)]
    assert w.chan.decide("F1-2", make_question(), 30) == ("B", "default")
    last = w.fake.sent_texts()[-1]
    assert "\n" not in last and "30 min" in last and "recomendada" in last and "Hacer más" in last


def test_decide_without_default_waits_however_long_it_takes(w):
    now = [0.0]
    w.chan._clock = lambda: now[0]
    w.script += [lambda: now.__setitem__(0, 10 * 3600.0), lambda: now.__setitem__(0, 40 * 3600.0),
                 lambda: press(w, "Hacer lo mínimo")]
    assert w.chan.decide("F1-2", make_question(), None) == ("A", "user")


def test_late_answer_to_a_question_nobody_waits_for_gets_an_explanation(w):
    w.fake.add_callback("q41:B", message_id=5)
    w.poller.poll_once()
    w.chan.pump()
    assert any("ya no está activa" in t for t in w.fake.sent_texts())
    assert w.fake.calls("editMessageReplyMarkup")


def test_stale_answer_while_another_question_waits_is_explained_too(w):
    def stale_then_answer():
        w.fake.add_callback("q77:A", message_id=3)
        w.poller.poll_once()
    w.script.append(stale_then_answer)
    w.script.append(lambda: press(w, "Hacer lo mínimo"))
    assert w.chan.decide("F1-2", make_question(), 30) == ("A", "user")
    assert any("ya no está activa" in t for t in w.fake.sent_texts())


# ---------- /revisar ----------

def test_revisar_is_queued_then_reopens_the_step_with_the_comment(w):
    w.fake.add_message("/revisar F1-2 no quiero esa decisión sobre el formato")
    w.poller.poll_once()
    assert "Se aplica" in w.fake.sent_texts()[-1]
    w.chan.pump()
    assert ("reopen", "F1-2", "no quiero esa decisión sobre el formato") in w.ctl.calls
    assert "reabierto" in w.fake.sent_texts()[-1]


def test_revisar_needs_a_step_and_a_comment(w):
    for t in ("/revisar", "/revisar F1-2", "/revisar loquesea algo"):
        w.fake.add_message(t)
    w.poller.poll_once()
    w.chan.pump()
    assert sum("Uso: /revisar" in t for t in w.fake.sent_texts()) == 3
    assert not [c for c in w.ctl.calls if c[0] == "reopen"]


def test_revisar_wakes_up_idle(w):
    w.script.append(lambda: (w.fake.add_message("/revisar F1-2 otra vez"), w.poller.poll_once()))
    assert w.chan.idle("done") is True
    assert "/revisar" in tg.HELP


# ---------- resumen diario ----------

def test_poller_sends_the_daily_summary_when_the_reader_says_it_is_due(w):
    reader = Reader()
    reader.summaries = ["RESUMEN DEL DÍA"]
    poller = make_poller(w)
    poller.reader = reader
    poller.maybe_summary()
    poller.maybe_summary()  # ya enviado: el lector no devuelve nada más
    assert w.fake.sent_texts() == ["RESUMEN DEL DÍA"]


def test_summary_failure_does_not_kill_the_poller(w):
    class Broken(Reader):
        def summary_if_due(self, now):
            raise RuntimeError("base bloqueada")
    poller = make_poller(w)
    poller.reader = Broken()
    poller.maybe_summary()
    assert w.fake.sent_texts() == []


# ---------- /stop ----------

def test_stop_is_acknowledged_and_idle_returns_false(w):
    w.fake.add_message("/stop")
    w.poller.poll_once()
    assert "Se aplica" in w.fake.sent_texts()[-1]
    assert w.chan.stop_requested() is False  # aún no se ha aplicado
    assert w.chan.idle("done") is False
    assert w.chan.stop_requested() is True
    assert "/stop" in tg.HELP
    assert any("Parando" in t for t in w.fake.sent_texts())


def test_stop_while_a_question_waits_returns_none(w):
    w.script.append(lambda: (w.fake.add_message("/stop"), w.poller.poll_once()))
    assert w.chan.decide("F1-2", make_question(), 30) == (None, None)
    assert w.chan.stop_requested() is True


def test_telegram_channel_declares_that_it_listens(w):
    assert w.chan.listens is True


# ---------- revisor de planes: veredicto encima del plan y tres botones ----------

REVIEW = {"verdict": "revisar", "points": ["Falta el caso vacío", "La comprobación usa red"],
          "suggested": "Añade el caso vacío y quita gh"}


def test_approve_with_review_puts_verdict_and_points_above_the_plan_with_three_buttons(w):
    w.script.append(lambda: press(w, "Aprobar"))
    assert w.chan.approve("F3-3", "## Tests\n- uno", REVIEW) is True
    sent = w.fake.calls("sendMessage")[0]
    text = sent["text"]
    assert text.index("revisar") < text.index("## Tests")  # el veredicto va encima del plan
    assert "Falta el caso vacío" in text and "La comprobación usa red" in text
    labels = [b["text"] for row in sent["reply_markup"]["inline_keyboard"] for b in row]
    assert labels == ["Aprobar", "Revisar con lo sugerido", "Revisar con mi texto"]


def test_approve_revisar_con_lo_sugerido_returns_the_suggested_text(w):
    w.script.append(lambda: press(w, "Revisar con lo sugerido"))
    assert w.chan.approve("F3-3", "plan", REVIEW) == ("revise", "Añade el caso vacío y quita gh")


def test_approve_revisar_con_mi_texto_asks_for_the_comment_and_returns_it(w):
    w.script.append(lambda: press(w, "Revisar con mi texto"))
    w.script.append(lambda: (w.fake.add_message("Mejor sin la tabla nueva"), w.poller.poll_once()))
    assert w.chan.approve("F3-3", "plan", REVIEW) == ("revise", "Mejor sin la tabla nueva")
    assert any("Escribe" in t for t in w.fake.sent_texts()[1:])  # pide el texto


def test_approve_with_review_still_accepts_yes_and_no_as_text(w):
    w.script.append(lambda: (w.fake.add_message("ok"), w.poller.poll_once()))
    assert w.chan.approve("F3-3", "plan", REVIEW) is True
    w.script.append(lambda: (w.fake.add_message("no"), w.poller.poll_once()))
    assert w.chan.approve("F3-3", "plan", REVIEW) is False


def test_approve_without_review_keeps_the_old_buttons(w):
    w.script.append(lambda: press(w, "OK"))
    assert w.chan.approve("F2-2", "plan") is True
    labels = [b["text"] for row in w.fake.calls("sendMessage")[0]["reply_markup"]["inline_keyboard"] for b in row]
    assert not any("Revisar" in l for l in labels)
