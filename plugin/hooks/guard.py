"""PreToolUse (Bash): bloquea git destructivo o que publica, y la lectura de .env.

Git solo lo toca el orquestador. Un hook se puede esquivar con un comando raro;
el diff final que revisa el orquestador es la red de seguridad.
Bloquear = exit 2 con el motivo en stderr.
"""
import json
import re
from fnmatch import fnmatch
import shlex
import sys

BLOCKED_SUBCOMMANDS = {"push", "merge", "rebase", "tag", "clean"}
SHELLS = {"bash", "sh", "zsh", "dash", "cmd", "powershell", "pwsh"}
WRAPPERS = {"sudo", "command", "env", "exec", "nohup", "time"}
GIT_OPTS_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"}
ENV_FILE = re.compile(r"^\.env(?:$|[._-])")  # .env, .env.local, .env-prod; no .environ ni .envrc
ENV_OK = re.compile(r"^\.env\.(example|sample|template|dist)$")
SPLIT = re.compile(r"&&|\|\||[;|&\n]")
SUBST = re.compile(r"\$\(([^()]*)\)|`([^`]*)`")
# Un token puede llevar la ruta pegada: <.env, --env-file=.env, @.env, HEAD:.env, open('.env'), -f.env
GLUE = re.compile(r"""[<>=@:(){}\[\],'"]""")
SHORT_OPT = re.compile(r"^-[A-Za-z](?=\.env)")


def _tokens(segment):
    try:
        return shlex.split(segment.replace("\\", "/"), posix=True)
    except ValueError:
        return segment.split()


def _basename(tok):
    name = tok.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name[:-4] if name.endswith(".exe") else name


def _git_reason(args):
    """`args` = lo que sigue a `git`."""
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in GIT_OPTS_WITH_VALUE else 1
    if i >= len(args):
        return None
    sub, rest = args[i], args[i + 1:]
    if any(a == "--force" or a.startswith("--force-") or a == "-f" and sub == "push"
           for a in args):
        return "git con --force"
    if sub in BLOCKED_SUBCOMMANDS:
        return f"git {sub}: solo lo ejecuta el orquestador"
    if sub == "reset" and "--hard" in rest:
        return "git reset --hard: solo lo ejecuta el orquestador"
    if sub == "branch" and "-D" in rest:
        return "git branch -D: solo lo ejecuta el orquestador"
    return None


def _env_reason(tokens):
    for t in tokens:
        for part in GLUE.split(t):
            name = _basename(SHORT_OPT.sub("", part))
            glob = any(c in name for c in "*?") and (name.startswith(".e") or name.endswith(".env")) \
                and fnmatch(".env", name)
            if glob or ENV_FILE.match(name) and not ENV_OK.match(name):
                return "leer .env está prohibido"
    return None


def check_command(command, depth=0):
    """Motivo del bloqueo, o None si el comando se puede ejecutar."""
    if not command or not command.strip() or depth > 3:
        return None
    for m in SUBST.finditer(command):
        reason = check_command(m.group(1) or m.group(2), depth + 1)
        if reason:
            return reason
    for segment in SPLIT.split(command):
        toks = _tokens(segment)
        while toks and ("=" in toks[0] and not toks[0].startswith("-")
                        or _basename(toks[0]) in WRAPPERS):
            toks = toks[1:]
        if not toks:
            continue
        prog = _basename(toks[0])
        if prog == "git":
            reason = _git_reason(toks[1:])
        elif prog in SHELLS:
            reason = next((check_command(t, depth + 1) for t in toks[1:]
                           if " " in t.strip() and not t.startswith("-")), None)
        else:
            reason = None
        reason = reason or _env_reason(toks)
        if reason:
            return reason
    return None


def main():
    try:
        payload = json.load(sys.stdin)
        command = (payload.get("tool_input") or {}).get("command") or ""
    except (ValueError, AttributeError):
        return 0
    sys.stderr.reconfigure(encoding="utf-8")  # en Windows el defecto es cp1252
    reason = check_command(command)
    if reason:
        print(f"Bloqueado por guard.py: {reason}. Git y .env no los toca el implementador; "
              "si hace falta, déjalo en questions.md.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
