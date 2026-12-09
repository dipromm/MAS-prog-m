"""Claude falso para los tests: nunca se llama al real.

Guion: el fichero JSON de FAKE_CLAUDE_SCENARIO es una lista de pasos; cada
llamada consume el siguiente (el último se repite). Cada paso es un dict:
  mode: ok | error | limit | sleep | garbage | fixture (salida real guardada)
        credit (saldo insuficiente) | credit_if_key (falla así solo si hay ANTHROPIC_API_KEY, si no va bien)
        network (sin JSON, "Unable to connect ... ECONNRESET" por stderr)
        credit_stderr (como credit pero sin JSON, el aviso va por stderr) | leak (vuelca la clave en la salida)
  cost, turns, text, reset (texto tras el aviso de límite), subtype
Cada llamada añade una línea JSON {argv, stdin} a FAKE_CLAUDE_LOG.

El guion también puede ser un dict {rol: [pasos]} (clave "*" para los roles sin guion): cada
rol lleva su propio contador, que se guarda junto al guion (nunca en tests/fixtures/).
Un paso admite además `actions`, que el falso ejecuta como lo haría el rol real:
  {"write": ruta, "text": texto}   escribe un fichero (relativa al cwd del claude)
  {"delete": ruta}                 borra un fichero
En las rutas, {runs} es la carpeta runs/<paso>/ que el prompt da en «Directorio de trabajo del
paso (ruta absoluta): ...» y {step} es MAS_STEP.
"""
import re
import json
import os
import sys
import time
from pathlib import Path


def do_actions(actions, prompt):
    m = re.search(r"ruta absoluta[)]: (.+)", prompt)
    subs = {"{runs}": m.group(1).strip() if m else "", "{step}": os.environ.get("MAS_STEP", "")}

    def sub(text):
        for k, v in subs.items():
            text = text.replace(k, v)
        return text

    for a in actions:
        if "write" in a:
            f = Path(sub(a["write"]))
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(sub(a.get("text", "")), encoding="utf-8", newline=chr(10))
        elif "delete" in a:
            Path(sub(a["delete"])).unlink(missing_ok=True)


def main():
    sys.stdout.reconfigure(encoding="utf-8")  # como el claude real; en Windows sería cp1252
    sys.stdin.reconfigure(encoding="utf-8")  # el runner escribe el prompt en UTF-8
    argv, stdin = sys.argv[1:], sys.stdin.read()
    log = os.environ.get("FAKE_CLAUDE_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as f:
            env = {k: os.environ.get(k) for k in ("MAS_ROLE", "MAS_STEP")}
            f.write(json.dumps({"argv": argv, "stdin": stdin, "env": env,
                                "api_key": os.environ.get("ANTHROPIC_API_KEY"),
                                "runs": os.environ.get("MAS_RUNS"),
                                "allow": os.environ.get("MAS_ALLOW_PROTECTED")}) + "\n")
    scen = Path(os.environ["FAKE_CLAUDE_SCENARIO"])
    data = json.loads(scen.read_text(encoding="utf-8"))
    counter = scen.with_suffix(".n")
    if isinstance(data, dict):
        role = os.environ.get("MAS_ROLE", "")
        key = role if role in data else "*"
        steps = data.get(key) or [{"mode": "ok"}]
        counts = json.loads(counter.read_text(encoding="utf-8")) if counter.exists() else {}
        n = counts.get(key, 0)
        counts[key] = n + 1
        counter.write_text(json.dumps(counts), encoding="utf-8")
    else:
        steps = data
        n = int(counter.read_text(encoding="utf-8")) if counter.exists() else 0
        counter.write_text(str(n + 1), encoding="utf-8")
    step = steps[min(n, len(steps) - 1)]
    do_actions(step.get("actions") or [], stdin)
    mode = step.get("mode", "ok")
    if mode == "credit_if_key":
        mode = "credit" if os.environ.get("ANTHROPIC_API_KEY") else "ok"
    if mode == "credit_stderr":
        print("Credit balance is too low", file=sys.stderr)
        return 1
    if mode == "leak":
        print("fallo con la clave " + os.environ.get("ANTHROPIC_API_KEY", ""))
        return 1
    if mode == "network":  # caída de red: sin JSON, el aviso va por stderr
        print("API Error: Unable to connect to API (ECONNRESET)", file=sys.stderr)
        return 1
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
        "is_error": mode in ("error", "limit", "credit"),
        "result": step.get("text", "hecho"),
        "session_id": "fake-session",
        "num_turns": step.get("turns", 3),
        "duration_ms": 1200,
        "total_cost_usd": step.get("cost", 0.25),
        "usage": {"input_tokens": 100, "output_tokens": 50,
                  "cache_read_input_tokens": 7, "cache_creation_input_tokens": 3},
    }
    if mode == "credit":
        result["result"] = step.get("text", "Credit balance is too low")
    if mode == "limit":
        result["result"] = "Claude AI usage limit reached" + step.get("reset", "")
    print(json.dumps(result))
    return 1 if mode in ("error", "credit") else 0


if __name__ == "__main__":
    sys.exit(main())
