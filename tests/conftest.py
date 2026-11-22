import pytest


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    """Never touch the real Yoraito home: every test gets its own."""
    monkeypatch.setenv("YORAITO_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("YORAITO_EXPENSES_HOME", str(tmp_path / "expenses"))
