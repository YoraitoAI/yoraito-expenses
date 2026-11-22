import pytest

from yoraito_expenses.events import EventLog
from yoraito_expenses.policy import Policy
from yoraito_expenses.service import Actor, ExpenseService


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    """Never touch the real Yoraito home: every test gets its own."""
    monkeypatch.setenv("YORAITO_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("YORAITO_EXPENSES_HOME", str(tmp_path / "expenses"))


@pytest.fixture
def svc(tmp_path):
    return ExpenseService(EventLog(tmp_path / "events.jsonl"), Policy(), base_currency="USD")


ALICE = Actor.of("alice", "employee")
BOB = Actor.of("bob", "manager")
CAROL = Actor.of("carol", "finance")
DAN = Actor.of("dan", "cfo")
