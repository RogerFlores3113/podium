"""What the tests of the client share. Podium's own tool server has its tests here too, so nothing happens by itself."""

import pytest

from app.mcp import connection


@pytest.fixture
def journal(tmp_path):
    """Where a plain server writes down what happens to it."""
    return tmp_path / "journal"


@pytest.fixture
def quick(monkeypatch):
    """A server that failed is tried again at once."""
    monkeypatch.setattr(connection, "FIRST_PAUSE", 0.02)
