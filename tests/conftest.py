import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))  # fake_gh, test_loop... importables desde los scripts de apoyo


@pytest.fixture(autouse=True)
def no_security_tools(tmp_path_factory, monkeypatch):
    """bin/mas-check no exige gitleaks ni los audit en los tests (salvo los que fijan otro MAS_CONFIG)."""
    f = tmp_path_factory.mktemp("cfg") / "mas.yaml"
    f.write_text("gates: {security: {gitleaks: false, cargo_audit: false, pip_audit: false}}\n", encoding="utf-8")
    monkeypatch.setenv("MAS_CONFIG", str(f))


def pytest_collection_modifyitems(items):
    for item in items:  # los tests con pytest real en las puertas son lentos por definición
        if "real_gates" in item.keywords:
            item.add_marker(pytest.mark.slow)
