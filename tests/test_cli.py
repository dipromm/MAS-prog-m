import subprocess
import sys
from pathlib import Path

from mas.cli import main
from mas.state import State

ROOT = Path(__file__).resolve().parent.parent


def run(tmp_path, *args):
    return main(["--db", str(tmp_path / "x.db"), *args])


def plan_args(tmp_path):
    return ["--plan", str(ROOT / "plan"), "--out", str(tmp_path / "out")]


def test_status_empty_db(tmp_path, capsys):
    assert run(tmp_path, "status") == 0
    assert "0 pasos" in capsys.readouterr().out


def test_python_dash_m(tmp_path):
    r = subprocess.run(
        [sys.executable, "-m", "mas", "--db", str(tmp_path / "x.db"), "status"],
        capture_output=True, text=True, encoding="utf-8",
    )
    assert r.returncode == 0 and "0 pasos" in r.stdout


def test_next_returns_f1_1(tmp_path, capsys):
    assert run(tmp_path, *plan_args(tmp_path), "next") == 0
    assert capsys.readouterr().out.split()[0] == "F1-1"


def test_next_marks_f0_done_and_status(tmp_path, capsys):
    run(tmp_path, *plan_args(tmp_path), "next")
    capsys.readouterr()
    run(tmp_path, "status")
    out = capsys.readouterr().out
    assert "74 pasos" in out and "done: 8" in out and "pending: 66" in out
    assert "F0  8/8" in out and "F1  0/6" in out


def test_next_follows_state(tmp_path, capsys):
    run(tmp_path, *plan_args(tmp_path), "next")
    with State(tmp_path / "x.db") as st:
        st.set_status("F1-1", "done")
    capsys.readouterr()
    run(tmp_path, *plan_args(tmp_path), "next")
    assert capsys.readouterr().out.split()[0] == "F1-2"


def test_next_when_nothing_left(tmp_path, capsys):
    run(tmp_path, *plan_args(tmp_path), "next")
    with State(tmp_path / "x.db") as st:
        for s in st.all():
            st.set_status(s.id, "done")
    capsys.readouterr()
    assert run(tmp_path, *plan_args(tmp_path), "next") == 0
    assert "no quedan" in capsys.readouterr().out.lower()


def test_sync_generates_everything(tmp_path):
    out = tmp_path / "out"
    assert run(tmp_path, *plan_args(tmp_path), "sync") == 0
    assert len(list((out / "steps").glob("*.md"))) == 74
    assert (out / "policy.yaml").exists()
    assert (out / "ref" / "plan-maximo-rendimiento").is_dir()


def test_manual_step_stays_pending(tmp_path):
    run(tmp_path, *plan_args(tmp_path), "next")
    with State(tmp_path / "x.db") as st:
        assert st.get("F1-0").status == "pending"


# ---------- M6: run | step | pause | resume ----------

import yaml  # noqa: E402

from mas import cli  # noqa: E402


def cfg_file(tmp_path, **extra):
    cfg = {"paths": {"runs": str(tmp_path / "runs"), "db": str(tmp_path / "x.db"),
                     "target": str(tmp_path / "target"), "ledger": str(tmp_path / "ledger.csv"),
                     "plugin": "plugin"},
           "models": {"planner": "opus", "implementer": "sonnet", "reviewer": "opus", "summarizer": "haiku"},
           "tools": {"planner": ["Read"], "implementer": ["Read"], "reviewer": ["Read"], "summarizer": ["Read"]},
           "budgets": {"step_usd": 5.0, "phase_usd": 50.0, "max_turns": 40, "max_attempts": 3},
           "git": {"remote": "origin", "main": "main"}, "ci": {"poll_s": 3, "appear_timeout_s": 9},
           **extra}
    f = tmp_path / "config.yaml"
    f.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return f


def test_pause_creates_flag_and_resume_removes_it(tmp_path, capsys):
    cfg = cfg_file(tmp_path)
    assert main(["--config", str(cfg), "pause"]) == 0
    assert (tmp_path / "runs" / "pause.flag").exists()
    main(["--config", str(cfg), "status"])
    assert "en pausa" in capsys.readouterr().out
    assert main(["--config", str(cfg), "resume"]) == 0
    assert not (tmp_path / "runs" / "pause.flag").exists()
    main(["--config", str(cfg), "status"])
    assert "en pausa" not in capsys.readouterr().out


def test_resume_requeues_blocked_steps_keeping_stage_and_cost(tmp_path, capsys):
    cfg = cfg_file(tmp_path)
    with State(tmp_path / "x.db") as st:
        for i in ("F1-1", "F1-2", "F1-3"):
            st.add(i)
        st.set_status("F1-1", "blocked")
        st.set_status("F1-2", "failed")
        st.set_status("F1-3", "done")
        st.set_stage("F1-1", "implement")
        st.add_attempt("F1-1")
        st.add_cost("F1-1", 2.0)
    assert main(["--config", str(cfg), "resume"]) == 0
    assert "2" in capsys.readouterr().out
    with State(tmp_path / "x.db") as st:
        a, b, c = st.get("F1-1"), st.get("F1-2"), st.get("F1-3")
        assert (a.status, a.attempts, a.stage, a.cost) == ("pending", 0, "implement", 2.0)
        assert b.status == "pending" and c.status == "done"


def test_build_loop_wires_config_policy_and_target(tmp_path):
    cfg = cfg_file(tmp_path)
    args = cli.build_parser().parse_args(["--config", str(cfg), "--plan", str(ROOT / "plan"),
                                          "--out", str(tmp_path / "out"), "status"])
    cli.finish_args(args)
    from mas.channel import ConsoleChannel
    with State(args.db) as st:
        loop = cli.build_loop(args, st, ConsoleChannel(print_fn=lambda *_: None))
    assert loop.target == tmp_path / "target" and loop.runs == tmp_path / "runs"
    assert loop.classes["F2-2"] == "critical" and "F1-1" in loop.by_id
    assert loop.ops.remote == "origin" and loop.ops.poll_s == 3 and loop.ops.appear_timeout_s == 9
    assert loop.runner.target == tmp_path / "target"


def test_runner_accepts_a_command_list_in_config(tmp_path):
    from mas.runner import Runner
    cfg = cfg_file(tmp_path, runner={"claude": ["python", "fake.py"]})
    cfg = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    assert Runner(cfg, tmp_path).claude_cmd == ["python", "fake.py"]


def test_step_command_rejects_unknown_id(tmp_path, capsys):
    cfg = cfg_file(tmp_path)
    assert main(["--config", str(cfg), "--plan", str(ROOT / "plan"), "--out", str(tmp_path / "out"),
                 "step", "F9-9"]) == 2
    assert "F9-9" in capsys.readouterr().err


def test_run_with_unmet_dependencies_is_an_error(tmp_path, capsys):
    cfg = cfg_file(tmp_path)
    assert main(["--config", str(cfg), "--plan", str(ROOT / "plan"), "--out", str(tmp_path / "out"),
                 "step", "F1-2"]) == 2
    assert "F1-1" in capsys.readouterr().err


# ---------- M7: canal (console o telegram) y telegram-setup ----------

import threading  # noqa: E402
from datetime import datetime  # noqa: E402

import pytest  # noqa: E402

from fake_telegram import CHAT, TOKEN, FakeTelegram  # noqa: E402
from mas import telegram as tg  # noqa: E402


@pytest.fixture
def fake():
    f = FakeTelegram().start()
    yield f
    f.stop()


def tg_cfg(tmp_path, fake, channel="telegram", env_text=None):
    env = tmp_path / ".env"
    env.write_text(f"TELEGRAM_BOT_TOKEN={TOKEN}\n" if env_text is None else env_text, encoding="utf-8")
    f = cfg_file(tmp_path, channel=channel, telegram={"api_base": fake.url, "poll_interval_s": 1, "long_poll_s": 0})
    data = yaml.safe_load(f.read_text(encoding="utf-8"))
    data["paths"]["env"] = str(env)
    f.write_text(yaml.safe_dump(data), encoding="utf-8")
    return f, env


def test_telegram_setup_saves_the_chat_id_and_never_prints_the_token(tmp_path, fake, capsys, monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    cfg, env = tg_cfg(tmp_path, fake)
    fake.add_message("hola", chat=777)
    assert main(["--config", str(cfg), "telegram-setup"]) == 0
    out = capsys.readouterr()
    assert "777" in out.out and TOKEN not in out.out + out.err
    assert tg.load_env(env) == {"TELEGRAM_BOT_TOKEN": TOKEN, "TELEGRAM_CHAT_ID": "777"}


def test_telegram_setup_without_token_explains(tmp_path, fake, capsys, monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    cfg, _ = tg_cfg(tmp_path, fake, env_text="")
    assert main(["--config", str(cfg), "telegram-setup"]) == 2
    assert "TELEGRAM_BOT_TOKEN" in capsys.readouterr().err


def test_telegram_setup_without_messages_fails_with_instructions(tmp_path, fake, capsys, monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    cfg, env = tg_cfg(tmp_path, fake)
    assert main(["--config", str(cfg), "telegram-setup"]) == 2
    out = capsys.readouterr()
    assert "mensaje" in out.err and "@mas_test_bot" in out.out and TOKEN not in out.out + out.err
    assert "TELEGRAM_CHAT_ID" not in tg.load_env(env)


def test_telegram_setup_api_error_is_reported_without_token(tmp_path, fake, capsys, monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    cfg, env = tg_cfg(tmp_path, fake, env_text="TELEGRAM_BOT_TOKEN=999:MAL-TOKEN-xyz\n")
    assert main(["--config", str(cfg), "telegram-setup"]) == 2
    err = capsys.readouterr().err
    assert "Unauthorized" in err and "MAL-TOKEN-xyz" not in err


def args_for(tmp_path, cfg):
    args = cli.build_parser().parse_args(["--config", str(cfg), "--plan", str(ROOT / "plan"),
                                          "--out", str(tmp_path / "out"), "status"])
    cli.finish_args(args)
    return args


def test_build_channel_picks_console_by_default_and_telegram_from_config(tmp_path, fake, monkeypatch):
    from mas.channel import ConsoleChannel
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    assert isinstance(cli.build_channel(args_for(tmp_path, cfg_file(tmp_path))), ConsoleChannel)
    cfg, env = tg_cfg(tmp_path, fake, env_text=f"TELEGRAM_BOT_TOKEN={TOKEN}\nTELEGRAM_CHAT_ID={CHAT}\n")
    chan = cli.build_channel(args_for(tmp_path, cfg))
    assert isinstance(chan, tg.TelegramChannel) and chan.chat_id == str(CHAT)


def test_build_channel_unknown_value_is_a_clear_error(tmp_path, capsys):
    cfg = cfg_file(tmp_path, channel="whatsapp")
    assert main(["--config", str(cfg), "--plan", str(ROOT / "plan"), "--out", str(tmp_path / "out"),
                 "step", "F1-1"]) == 2
    assert "whatsapp" in capsys.readouterr().err


def test_telegram_channel_without_chat_id_is_a_clear_error(tmp_path, fake, capsys, monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    cfg, _ = tg_cfg(tmp_path, fake)
    assert main(["--config", str(cfg), "--plan", str(ROOT / "plan"), "--out", str(tmp_path / "out"),
                 "step", "F1-1"]) == 2
    err = capsys.readouterr().err
    assert "TELEGRAM_CHAT_ID" in err and "telegram-setup" in err and TOKEN not in err


def test_build_loop_attaches_the_channel_and_on_wait_reaches_telegram(tmp_path, fake, monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    cfg, _ = tg_cfg(tmp_path, fake, env_text=f"TELEGRAM_BOT_TOKEN={TOKEN}\nTELEGRAM_CHAT_ID={CHAT}\n")
    args = args_for(tmp_path, cfg)
    chan = cli.build_channel(args)
    with State(args.db) as st:
        loop = cli.build_loop(args, st, chan)
        assert chan.ctl is loop
        loop.runner.on_wait("planner", datetime(2026, 12, 4, 18, 30))
    text = fake.sent_texts()[-1]
    assert "Límite de uso" in text and "planner" in text and "18:30" in text


def test_reader_gives_state_budget_and_log_from_another_thread(tmp_path):
    from mas.report import Reader
    cfg = yaml.safe_load(cfg_file(tmp_path).read_text(encoding="utf-8"))
    with State(tmp_path / "x.db") as st:
        st.add("F1-1")
        st.set_status("F1-1", "running")
    (tmp_path / "runs" / "F1-1").mkdir(parents=True)
    (tmp_path / "runs" / "F1-1" / "log.md").write_text("una linea\n", encoding="utf-8")
    reader = Reader(tmp_path / "x.db", cfg, tmp_path)
    got = {}
    t = threading.Thread(target=lambda: got.update(s=reader.status(), b=reader.budget(), l=reader.log("F1-1")))
    t.start()
    t.join(10)
    assert "F1-1" in got["s"] and "Total" in got["b"] and "una linea" in got["l"]


def test_telegram_listen_needs_the_telegram_channel(tmp_path, capsys):
    cfg = cfg_file(tmp_path)  # channel por defecto: console
    assert main(["--config", str(cfg), "--plan", str(ROOT / "plan"), "--out", str(tmp_path / "out"),
                 "telegram-listen"]) == 2
    assert "channel: telegram" in capsys.readouterr().err


def test_telegram_listen_announces_and_answers_status_until_ctrl_c(tmp_path, fake, monkeypatch, capsys):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    cfg, _ = tg_cfg(tmp_path, fake, env_text=f"TELEGRAM_BOT_TOKEN={TOKEN}\nTELEGRAM_CHAT_ID={CHAT}\n")
    with State(tmp_path / "x.db") as st:
        st.add("F1-1")

    def listen(self, stop=None):  # deja que el hilo de sondeo conteste /status y luego Ctrl+C
        import time
        fake.add_message("/status")
        deadline = time.time() + 5
        while time.time() < deadline and not any("Fase F1" in t for t in fake.sent_texts()):
            time.sleep(0.02)
        raise KeyboardInterrupt
    monkeypatch.setattr(tg.TelegramChannel, "listen", listen)
    assert main(["--config", str(cfg), "--plan", str(ROOT / "plan"), "--out", str(tmp_path / "out"),
                 "telegram-listen"]) == 0
    texts = fake.sent_texts()
    assert any("escuchando" in t.lower() for t in texts)
    assert any("Fase F1" in t for t in texts)  # /status contestado desde el hilo de sondeo
    assert TOKEN not in capsys.readouterr().out


def test_next_treats_skipped_as_satisfied(tmp_path, capsys):
    run(tmp_path, *plan_args(tmp_path), "next")
    with State(tmp_path / "x.db") as st:
        st.set_status("F1-1", "skipped")
    capsys.readouterr()
    run(tmp_path, *plan_args(tmp_path), "next")
    assert capsys.readouterr().out.split()[0] == "F1-2"


def test_telegram_listen_refuses_when_another_process_already_polls(tmp_path, fake, capsys, monkeypatch):
    import os
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    cfg, _ = tg_cfg(tmp_path, fake, env_text=f"TELEGRAM_BOT_TOKEN={TOKEN}\nTELEGRAM_CHAT_ID={CHAT}\n")
    tg.Inbox(tmp_path / "x.db").lock_acquire("otro-proceso", pid=os.getpid())
    assert main(["--config", str(cfg), "--plan", str(ROOT / "plan"), "--out", str(tmp_path / "out"),
                 "telegram-listen"]) == 1
    out = capsys.readouterr()
    assert "otro proceso" in (out.out + out.err).lower() and TOKEN not in out.out + out.err
    assert fake.calls("getUpdates") == []  # no sondeó


def test_api_key_comes_from_env_file_or_environment(tmp_path, monkeypatch):
    monkeypatch.delenv("MAS_ANTHROPIC_API_KEY", raising=False)
    env = tmp_path / ".env"
    cfg = {"paths": {"env": str(env)}}
    assert cli.load_api_key(cfg) is None
    env.write_text("TELEGRAM_BOT_TOKEN=t\nMAS_ANTHROPIC_API_KEY=sk-ant-fichero\n", encoding="utf-8")
    assert cli.load_api_key(cfg) == "sk-ant-fichero"
    monkeypatch.setenv("MAS_ANTHROPIC_API_KEY", "sk-ant-entorno")
    assert cli.load_api_key(cfg) == "sk-ant-entorno"
    monkeypatch.setenv("MAS_ANTHROPIC_API_KEY", "  ")
    assert cli.load_api_key(cfg) == "sk-ant-fichero"


class _Chan:
    def __init__(self, stop=False):
        self.stop = stop

    def start(self):
        return True

    def close(self):
        pass

    def stop_requested(self):
        return self.stop


def test_run_exits_cleanly_on_ctrl_c(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "build_channel", lambda a: _Chan())
    monkeypatch.setattr(cli, "build_loop", lambda a, st, ch: object())

    def boom(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(cli, "run_with_idle", boom)
    assert cli.main(["--db", str(tmp_path / "x.db"), "run"]) == 0
    assert "Parado" in capsys.readouterr().out


def test_run_after_the_stop_command_exits_zero(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "build_channel", lambda a: _Chan(stop=True))
    monkeypatch.setattr(cli, "build_loop", lambda a, st, ch: object())
    monkeypatch.setattr(cli, "run_with_idle", lambda *a, **k: "paused")
    assert cli.main(["--db", str(tmp_path / "x.db"), "run"]) == 0


def _clean_env(monkeypatch, *names):
    """Quita las variables y deja a monkeypatch restaurarlas (si no existían, las borra al terminar)."""
    for n in names:
        monkeypatch.setenv(n, "x")
        monkeypatch.delenv(n)


def _fake_venv(tmp_path):
    import sys
    bindir = tmp_path / "venv" / ("Scripts" if sys.platform == "win32" else "bin")
    bindir.mkdir(parents=True)
    exe = bindir / ("python.exe" if sys.platform == "win32" else "python")
    exe.write_text("", encoding="utf-8")
    return tmp_path / "venv", bindir, exe


def test_target_venv_goes_first_in_path_and_sets_the_python_for_the_gates(tmp_path, monkeypatch):
    import os
    venv, bindir, exe = _fake_venv(tmp_path)
    monkeypatch.setenv("PATH", "/usr/bin")
    _clean_env(monkeypatch, "VIRTUAL_ENV", "MAS_TARGET_PYTHON")
    cli.activate_target_venv({"paths": {"target_venv": str(venv)}})
    assert os.environ["PATH"].split(os.pathsep)[0] == str(bindir)
    assert os.environ["MAS_TARGET_PYTHON"] == str(exe) and os.environ["VIRTUAL_ENV"] == str(venv)


def test_no_target_venv_changes_nothing(monkeypatch):
    import os
    monkeypatch.setenv("PATH", "/usr/bin")
    _clean_env(monkeypatch, "VIRTUAL_ENV", "MAS_TARGET_PYTHON")
    cli.activate_target_venv({"paths": {"target_venv": ""}})
    cli.activate_target_venv({"paths": {}})
    assert os.environ["PATH"] == "/usr/bin" and "MAS_TARGET_PYTHON" not in os.environ


def test_missing_target_venv_is_a_clear_error(tmp_path):
    import pytest
    with pytest.raises(cli.ConfigError) as e:
        cli.activate_target_venv({"paths": {"target_venv": str(tmp_path / "no-existe")}})
    assert "target_venv" in str(e.value) and "no-existe" in str(e.value)
