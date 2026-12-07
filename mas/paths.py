"""Rutas de config.yaml entre Windows y WSL2: `C:\\x` y `/mnt/c/x` son la misma carpeta."""
import os
import re
import sys

_WIN = re.compile(r"^([A-Za-z]):(?:[\\/](.*))?$")
_MNT = re.compile(r"^/mnt/([A-Za-z])(?:/(.*))?$")


def native_path(raw, platform=None):
    """Convierte `raw` al formato del sistema actual; lo que no es de unidad (relativas, URL) queda igual."""
    if not isinstance(raw, str):
        return raw
    platform = platform or sys.platform
    if raw == "~" or raw.startswith(("~/", "~\\")):  # ~ es la casa de quien corre el piloto
        raw = os.path.expanduser(raw)
    if platform == "win32":
        m = _MNT.match(raw)
        if m:
            rest = (m.group(2) or "").replace("/", "\\")
            return f"{m.group(1).upper()}:\\{rest}"
    else:
        m = _WIN.match(raw)
        if m:
            rest = (m.group(2) or "").replace("\\", "/")
            return f"/mnt/{m.group(1).lower()}" + (f"/{rest}" if rest else "")
    return raw


def native_paths(paths):
    return {k: native_path(v) for k, v in paths.items()}
