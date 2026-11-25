"""The read-only link to the accounting system: yoraito-core's real Xero connector, over a stand-in Xero."""

from datetime import date, datetime, timezone

import httpx
import pytest
from fake_xero import FakeXero
from yoraito_core.connectors.xero.client import XeroClient
from yoraito_core.connectors.xero.connector import XeroConnector
from yoraito_core.ratelimit import RateLimiter
from yoraito_core.storage import SnapshotStore

from yoraito_expenses import journals
from yoraito_expenses.accounting_link import AccountingLink, LinkError

TENANT = "00000000-0000-0000-0000-0000000000a1"
TODAY = datetime(2026, 11, 25, 9, 0, tzinfo=timezone.utc).timestamp()


class StaticAuth:
    def access_token(self, auth_id):
        return "test-token"

    def invalidate_access(self, auth_id):
        pass


@pytest.fixture
def world(tmp_path):
    fake = FakeXero()
    client = XeroClient(TENANT, "login-1", StaticAuth(), httpx.Client(transport=fake.transport()),
                        limiter=RateLimiter(per_minute=100000, per_second=100000), sleep=lambda s: None)
    link = AccountingLink(XeroConnector(client), SnapshotStore(tmp_path / "snap"), clock=lambda: TODAY)
    return fake, link


def journal(*specs):
    """A journal as the product stores one: each spec is (expense_id, day, narration, [(account, debit, credit)])."""
    entries = [{"expense_id": eid, "date": day, "currency": "USD", "narration": narr,
                "lines": [{"account": a, "debit": d, "credit": c} for a, d, c in lines]} for eid, day, narr, lines in specs]
    return {"journal_id": "journal-1", "format": "xero", "entries": entries}


LUNCH = ("e1111111-aaaa", "2026-11-04", "Expense e1111111 ann L'Oro Di Napoli", [("6400", "52.45", "0"), ("2100", "0", "52.45")])
FUEL = ("e2222222-bbbb", "2026-11-05", "Expense e2222222 ann Loves", [("6530", "47.26", "0"), ("2100", "0", "47.26")])


# ── the chart of accounts ───────────────────────────────────────────────────────────────────────────────────────

def test_the_chart_is_the_books_active_accounts_with_codes(world):
    fake, link = world
    assert link.sync_chart() == 10  # eleven accounts, one of them archived
    chart = link.chart()
    assert [a["code"] for a in chart] == sorted(a["code"] for a in chart)
    codes = {a["code"]: a for a in chart}
    assert "820" not in codes  # archived accounts are never offered
    assert codes["6400"]["name"] == "Meals and Entertainment" and codes["6400"]["is_expense"] is True
    assert codes["2100"]["is_expense"] is False and codes["200"]["is_expense"] is False


def test_the_chart_is_read_once_until_asked_again(world):
    fake, link = world
    link.chart()
    link.chart()
    assert fake.calls.count("GET /api.xro/2.0/Accounts") == 1
    link.sync_chart()
    assert fake.calls.count("GET /api.xro/2.0/Accounts") == 2


def test_status_names_the_organisation_and_when_the_chart_was_read(world):
    _, link = world
    assert link.status()["synced_at"] is None
    link.sync_chart()
    status = link.status()
    assert status == {"connected": True, "provider": "xero", "organisation": "Acme Corp (stand-in)", "synced_at": TODAY, "accounts": 10}


# ── was it booked? ──────────────────────────────────────────────────────────────────────────────────────────────

def test_before_the_import_nothing_is_found(world):
    _, link = world
    result = link.check(journal(LUNCH, FUEL))
    assert (result["booked"], result["different"], result["missing"]) == (0, 0, 2)
    assert {e["status"] for e in result["entries"]} == {"missing"}


def test_after_the_accountant_imports_the_file_every_expense_is_booked(world):
    fake, link = world
    j = journal(LUNCH, FUEL)
    assert fake.import_manual_journal_csv(journals.render(j, "xero")) == 2
    result = link.check(j)
    assert (result["booked"], result["different"], result["missing"]) == (2, 0, 0)
    assert [e["lines_found"] for e in result["entries"]] == [2, 2]


def test_only_what_was_imported_is_booked(world):
    fake, link = world
    fake.import_manual_journal_csv(journals.render(journal(LUNCH), "xero"))
    result = link.check(journal(LUNCH, FUEL))
    status = {e["expense_id"]: e["status"] for e in result["entries"]}
    assert status == {LUNCH[0]: "booked", FUEL[0]: "missing"}


def test_an_entry_posted_to_another_account_is_different_not_booked(world):
    fake, link = world
    moved = ("e1111111-aaaa", "2026-11-04", LUNCH[2], [("6600", "52.45", "0"), ("2100", "0", "52.45")])
    fake.import_manual_journal_csv(journals.render(journal(moved), "xero"))
    result = link.check(journal(LUNCH))
    assert result["entries"][0]["status"] == "different" and result["booked"] == 0 and result["different"] == 1


def test_an_entry_with_another_amount_is_different(world):
    fake, link = world
    changed = ("e1111111-aaaa", "2026-11-04", LUNCH[2], [("6400", "50.00", "0"), ("2100", "0", "50.00")])
    fake.import_manual_journal_csv(journals.render(journal(changed), "xero"))
    assert link.check(journal(LUNCH))["entries"][0]["status"] == "different"


def test_a_ledger_that_does_not_balance_is_refused_not_guessed(world):
    fake, link = world
    fake.import_manual_journal_csv(journals.render(journal(LUNCH), "xero"))
    fake.journals[0]["JournalLines"].pop()  # core refuses a journal whose lines do not add up to zero
    with pytest.raises(LinkError, match="does not balance"):
        link.check(journal(LUNCH))


def test_a_similar_narration_does_not_count(world):
    fake, link = world
    other = ("e9999999-zzzz", "2026-11-04", "Expense e9999999 ann L'Oro Di Napoli", LUNCH[3])
    fake.import_manual_journal_csv(journals.render(journal(other), "xero"))
    assert link.check(journal(LUNCH))["entries"][0]["status"] == "missing"


def test_an_empty_journal_is_checked_without_asking_the_books(world):
    fake, link = world
    assert link.check({"journal_id": "j", "entries": []})["entries"] == [] and fake.calls == []


def test_checking_twice_gives_the_same_answer_and_does_not_double_the_ledger(world):
    fake, link = world
    j = journal(LUNCH, FUEL)
    fake.import_manual_journal_csv(journals.render(j, "xero"))
    first, second = link.check(j), link.check(j)
    assert [e["status"] for e in first["entries"]] == [e["status"] for e in second["entries"]] == ["booked", "booked"]
    assert [e["lines_found"] for e in second["entries"]] == [2, 2]


# ── when the accounting system cannot be read ───────────────────────────────────────────────────────────────────

def test_a_refused_login_is_one_readable_error_that_holds_no_secret(world):
    fake, link = world
    fake.token_ok = False
    with pytest.raises(LinkError) as e:
        link.sync_chart()
    assert "xero could not be read" in str(e.value) and "test-token" not in str(e.value)
    with pytest.raises(LinkError):
        link.check(journal(LUNCH))


def test_a_network_failure_is_a_link_error(tmp_path):
    def down(request):
        raise httpx.ConnectError("no route")

    client = XeroClient(TENANT, "l", StaticAuth(), httpx.Client(transport=httpx.MockTransport(down)),
                        limiter=RateLimiter(per_minute=100000, per_second=100000), sleep=lambda s: None)
    link = AccountingLink(XeroConnector(client), SnapshotStore(tmp_path / "s"))
    with pytest.raises(LinkError, match="ConnectError"):
        link.sync_chart()


def test_the_link_only_ever_reads(world):
    fake, link = world
    link.sync_chart()
    link.check(journal(LUNCH))
    assert all(call.startswith("GET ") for call in fake.calls)  # not one POST, PUT or DELETE reached the books
    assert date  # the module imports date for the test data above


def test_a_line_marked_deleted_in_the_ledger_does_not_count_as_booked(world):
    """Xero journals cannot be deleted, but other connectors in core mark deleted lines: those must not make an expense look booked."""
    from yoraito_core.ledger import to_table

    fake, link = world
    j = journal(LUNCH)
    fake.import_manual_journal_csv(journals.render(j, "xero"))
    assert link.check(j)["entries"][0]["status"] == "booked"
    tenant = link.connector.tenant_id
    _, table = link.store.read(tenant, "general_ledger", partition="Accrual.2026-11")
    rows = table.to_pylist()
    for r in rows:
        r["is_deleted"] = True
    link.store.write(tenant, "general_ledger", to_table("general_ledger", rows), {"month": "2026-11", "accounting_method": "Accrual"},
                     partition="Accrual.2026-11")
    assert link._rows([LUNCH[2]]) == {}
