import json
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from conftest import ALICE, BOB, CAROL

from yoraito_expenses import notify
from yoraito_expenses.notify import DeliveryError, Notifier, Webhook

NOV = date(2026, 11, 10)


class Receiver:
    """A real HTTP server on localhost that records what it is sent and can be told to fail or redirect."""

    def __init__(self):
        self.got: list[dict] = []
        self.status = 200
        self.redirect_to: str | None = None
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                if self.path == "/elsewhere":
                    outer.got.append({"followed_redirect": True})
                if outer.redirect_to and self.path == "/hook":
                    self.send_response(302)
                    self.send_header("Location", outer.redirect_to)
                    self.end_headers()
                    return
                outer.got.append(json.loads(body))
                self.send_response(outer.status)
                self.end_headers()

            def log_message(self, *a):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/hook"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    @property
    def texts(self):
        return [m["text"] for m in self.got if "text" in m]


@pytest.fixture
def rx():
    r = Receiver()
    yield r
    r.close()


def notifier(rx, tmp_path, detail="minimal"):
    return Notifier(Webhook(rx.url, allow_private=True).send, tmp_path / "state.json", detail)


def run(svc, n):
    return n.deliver(svc.log.read(), svc.all())


def submitted(svc, vendor="Secret Clinic", amount="480.50"):
    eid = svc.create(ALICE, amount, "USD", vendor, NOV, receipt_sha256="ab" * 32)["id"]
    svc.submit(ALICE, eid)
    return eid


def test_the_default_message_names_who_and_what_but_never_the_money_or_the_vendor(svc, rx, tmp_path):
    n = notifier(rx, tmp_path)
    n.start_from_now(svc.log.read())
    eid = submitted(svc)
    svc.approve(BOB, eid)
    assert run(svc, n) == 2
    assert rx.texts == ["alice submitted an expense for approval", "alice's expense was approved by bob"]
    everything = json.dumps(rx.got)
    assert "Secret Clinic" not in everything and "480" not in everything


def test_full_detail_adds_vendor_amount_and_reason(svc, rx, tmp_path):
    n = notifier(rx, tmp_path, "full")
    n.start_from_now([])
    eid = submitted(svc)
    svc.reject(BOB, eid, "not business related")
    run(svc, n)
    assert rx.texts == ["alice submitted an expense for approval (Secret Clinic, 480.50 USD)",
                        "alice's expense (Secret Clinic, 480.50 USD) was rejected by bob: not business related"]


def test_the_whole_journey_is_announced_once_and_in_order(svc, rx, tmp_path):
    n = notifier(rx, tmp_path)
    n.start_from_now([])
    eid = submitted(svc)
    svc.approve(BOB, eid)
    batch = svc.schedule(CAROL, [eid], "ach", date(2026, 11, 30))["batch_id"]
    svc.pay_batch(CAROL, batch, date(2026, 11, 30), "R")
    run(svc, n)
    assert rx.texts == ["alice submitted an expense for approval", "alice's expense was approved by bob", "alice's expense was paid"]
    assert run(svc, n) == 0 and len(rx.texts) == 3  # nothing is sent twice


def test_turning_it_on_does_not_announce_history(svc, rx, tmp_path):
    submitted(svc)
    n = notifier(rx, tmp_path)
    assert run(svc, n) == 0 and rx.got == []  # first pass starts from now
    submitted(svc, vendor="New")
    assert run(svc, n) == 1


def test_a_failed_send_is_retried_next_pass_without_skipping_or_repeating(svc, rx, tmp_path):
    n = notifier(rx, tmp_path)
    n.start_from_now([])
    first, second = submitted(svc), submitted(svc)
    rx.status = 500
    assert run(svc, n) == 0 and rx.texts == ["alice submitted an expense for approval"]  # arrived, answered 500: not counted
    rx.status = 200
    del rx.got[:]
    assert run(svc, n) == 2  # both are sent now, in order, once
    assert rx.texts == ["alice submitted an expense for approval"] * 2 and first != second


def test_position_survives_a_restart(svc, rx, tmp_path):
    n = notifier(rx, tmp_path)
    n.start_from_now([])
    submitted(svc)
    run(svc, n)
    again = notifier(rx, tmp_path)  # a new process, same state file
    assert run(svc, again) == 0 and len(rx.texts) == 1


def test_events_that_are_not_worth_a_message_are_skipped_but_remembered(svc, rx, tmp_path):
    n = notifier(rx, tmp_path)
    n.start_from_now([])
    svc.create(ALICE, "5", "USD", "V", NOV)  # a draft: nothing to announce
    assert run(svc, n) == 0
    assert json.loads((tmp_path / "state.json").read_text())["sent_through_seq"] == svc.log.read()[-1]["seq"]


def test_a_burst_is_sent_in_batches_not_all_at_once(svc, rx, tmp_path, monkeypatch):
    monkeypatch.setattr(notify, "MAX_PER_PASS", 2)
    n = notifier(rx, tmp_path)
    n.start_from_now([])
    for _ in range(5):
        submitted(svc)
    assert [run(svc, n) for _ in range(4)] == [2, 2, 1, 0]


def test_a_redirect_is_a_failure_not_followed(svc, rx, tmp_path):
    rx.redirect_to = rx.url.replace("/hook", "/elsewhere")
    with pytest.raises(DeliveryError):
        Webhook(rx.url, allow_private=True).send("hello")
    assert {"followed_redirect": True} not in rx.got


def test_an_unreachable_webhook_is_a_delivery_error_not_a_crash(tmp_path):
    dead = Webhook("http://127.0.0.1:9/hook", allow_private=True, timeout=1)
    with pytest.raises(DeliveryError, match="could not reach"):
        dead.send("hello")


@pytest.mark.parametrize("url", ["http://127.0.0.1/hook", "http://localhost/hook", "http://169.254.169.254/latest",
                                 "http://10.0.0.5/hook", "file:///etc/passwd", "ftp://example.com/x",
                                 "https://user:pass@example.com/hook", "http://metadata.google.internal/x", ""])
def test_the_guard_refuses_internal_and_odd_addresses(url):
    with pytest.raises(ValueError):
        Webhook(url)


def test_a_public_https_url_is_accepted_without_connecting():
    assert Webhook("https://hooks.example.com/services/T000/B000/XXXX", resolve=False).url.startswith("https://hooks.")


def test_from_env_is_off_without_a_webhook_and_strict_with_a_bad_one(tmp_path):
    assert notify.from_env({}, tmp_path / "s.json") is None
    assert notify.from_env({"YORAITO_NOTIFY_WEBHOOK": "   "}, tmp_path / "s.json") is None
    with pytest.raises(SystemExit, match="not allowed"):
        notify.from_env({"YORAITO_NOTIFY_WEBHOOK": "http://127.0.0.1:9/x"}, tmp_path / "s.json")


def test_from_env_builds_a_notifier_and_reads_the_detail_setting(rx, tmp_path):
    env = {"YORAITO_NOTIFY_WEBHOOK": rx.url, "YORAITO_NOTIFY_ALLOW_PRIVATE": "1", "YORAITO_NOTIFY_DETAIL": "full"}
    n = notify.from_env(env, tmp_path / "s.json")
    assert n is not None and n.detail == "full"
    assert notify.from_env({**env, "YORAITO_NOTIFY_DETAIL": "anything else"}, tmp_path / "s.json").detail == "minimal"


def test_a_corrupt_state_file_restarts_from_now_rather_than_replaying_everything(svc, rx, tmp_path):
    submitted(svc)
    (tmp_path / "state.json").write_text("{not json")
    n = notifier(rx, tmp_path)
    assert run(svc, n) == 0 and rx.got == []


def test_the_background_loop_delivers_and_a_failing_pass_does_not_kill_it(svc, rx, tmp_path):
    n = notifier(rx, tmp_path)
    calls = {"n": 0}

    def read():
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("log unreadable for a moment")
        return svc.log.read(), svc.all()

    thread = n.start(read, interval=0.05)
    submitted(svc)
    for _ in range(100):
        if rx.texts:
            break
        threading.Event().wait(0.05)
    n.stop()
    thread.join(2)
    assert rx.texts == ["alice submitted an expense for approval"] and not thread.is_alive()
