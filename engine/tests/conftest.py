import os

import pytest


@pytest.fixture(autouse=True)
def private_folders(tmp_path, monkeypatch, request):
    """Tests never touch the real settings or models."""
    monkeypatch.setenv("SDX4_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("SDX4_CACHE_DIR", str(tmp_path / "cache"))
    if not request.node.get_closest_marker("weights"):
        monkeypatch.setenv("SDX4_MODELS_DIR", str(tmp_path / "models"))


def pytest_collection_modifyitems(items):
    if not os.environ.get("SDX4_TEST_WEIGHTS"):
        for item in items:
            if item.get_closest_marker("weights"):
                item.add_marker(pytest.mark.skip(reason="set SDX4_TEST_WEIGHTS=1"))
