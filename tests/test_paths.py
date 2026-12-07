"""Rutas de config.yaml: aceptan C:\\... y /mnt/c/... y se convierten al sistema en que corre."""
import pytest

from mas.cli import load_config
from mas.paths import native_path


@pytest.mark.parametrize("raw, plat, want", [
    ("/mnt/c/Proyectos/magic", "win32", "C:\\Proyectos\\magic"),
    ("/mnt/d/x", "win32", "D:\\x"),
    ("/mnt/c", "win32", "C:\\"),
    ("C:\\Proyectos\\magic", "linux", "/mnt/c/Proyectos/magic"),
    ("c:/Proyectos/magic", "linux", "/mnt/c/Proyectos/magic"),
    ("C:\\", "linux", "/mnt/c"),
    ("C:\\Proyectos\\magic", "win32", "C:\\Proyectos\\magic"),   # ya es nativa
    ("/mnt/c/Proyectos/magic", "linux", "/mnt/c/Proyectos/magic"),
    ("runs", "win32", "runs"),                                    # relativas, intactas
    ("plugin/protected.json", "linux", "plugin/protected.json"),
    ("/home/mario/magic", "win32", "/home/mario/magic"),          # ruta de WSL sin equivalente
])
def test_native_path(raw, plat, want):
    assert native_path(raw, platform=plat) == want


def test_load_config_converts_the_path_keys_only(tmp_path, monkeypatch):
    cfg = tmp_path / "c.yaml"
    cfg.write_text("paths:\n  root: C:\\Proyectos\\MAS\n  target: /mnt/c/Proyectos/magic\n  db: runs/state.db\n"
                   "telegram:\n  api_base: https://api.telegram.org\n", encoding="utf-8")
    monkeypatch.setattr("mas.paths.sys.platform", "linux")
    p = load_config(cfg)
    assert p["paths"] == {"root": "/mnt/c/Proyectos/MAS", "target": "/mnt/c/Proyectos/magic",
                          "db": "runs/state.db"}
    assert p["telegram"]["api_base"] == "https://api.telegram.org"   # las URL no se tocan
    monkeypatch.setattr("mas.paths.sys.platform", "win32")
    p = load_config(cfg)
    assert p["paths"]["root"] == "C:\\Proyectos\\MAS" and p["paths"]["target"] == "C:\\Proyectos\\magic"


def test_tilde_expands_to_the_home_of_the_current_system(monkeypatch):
    monkeypatch.setenv("HOME", "/home/mario")
    monkeypatch.setenv("USERPROFILE", "/home/mario")
    got = native_path("~/magic-ensayo", platform="linux")
    assert got.replace("\\", "/").endswith("/home/mario/magic-ensayo") and "~" not in got
    assert native_path("~", platform="linux").replace("\\", "/").endswith("/home/mario")
    assert native_path("a~b", platform="linux") == "a~b"
