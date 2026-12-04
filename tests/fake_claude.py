"""Claude falso para los tests: nunca se llama al real.

Guion: el fichero JSON de FAKE_CLAUDE_SCENARIO es una lista de pasos; cada
llamada consume el siguiente (el último se repite). Cada paso es un dict:
  mode: ok | error | limit | sleep | garbage | fixture (salida real guardada)
  cost, turns, text, reset (texto tras el aviso de límite), subtype
Cada llamada añade una línea JSON {argv, stdin} a FAKE_CLAUDE_LOG.
"""
import json
import os
import sys
import time
from pathlib import Path


def main():
    sys.stdout.reconfigure(encoding="utf-8")  # como el claude real; en Windows sería cp1252
    argv, stdin = sys.argv[1:], sys.stdin.read()
    log = os.environ.get("FAKE_CLAUDE_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as f:
            env = {k: os.environ.get(k) for k in ("MAS_ROLE", "MAS_STEP")}
            f.write(json.dumps({"argv": argv, "stdin": stdin, "env": env}) + "\n")
    scen = Path(os.environ["FAKE_CLAUDE_SCENARIO"])
    steps = json.loads(scen.read_text(encoding="utf-8"))
    counter = scen.with_suffix(".n")
    n = int(counter.read_text(encoding="utf-8")) if counter.exists() else 0
    counter.write_text(str(n + 1), encoding="utf-8")
    step = steps[min(n, len(steps) - 1)]
    mode = step.get("mode", "ok")
    if mode == "sleep":
        time.sleep(step.get("seconds", 60))
    if mode == "garbage":
        print("esto no es json")
        return 0
    if mode == "fixture":
        print((Path(__file__).parent / "fixtures" / "claude_ok.json").read_text(encoding="utf-8"))
        return 0
    result = {
        "type": "result",
        "subtype": step.get("subtype", "success"),
        "is_error": mode in ("error", "limit"),
        "result": step.get("text", "hecho"),
        "session_id": "fake-session",
        "num_turns": step.get("turns", 3),
        "duration_ms": 1200,
        "total_cost_usd": step.get("cost", 0.25),
        "usage": {"input_tokens": 100, "output_tokens": 50,
                  "cache_read_input_tokens": 7, "cache_creation_input_tokens": 3},
    }
    if mode == "limit":
        result["result"] = "Claude AI usage limit reached" + step.get("reset", "")
    print(json.dumps(result))
    return 1 if mode == "error" else 0


if __name__ == "__main__":
    sys.exit(main())
