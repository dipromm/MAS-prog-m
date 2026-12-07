import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))  # fake_gh, test_loop... importables desde los scripts de apoyo


def pytest_collection_modifyitems(items):
    for item in items:  # los tests con pytest real en las puertas son lentos por definición
        if "real_gates" in item.keywords:
            item.add_marker(pytest.mark.slow)
