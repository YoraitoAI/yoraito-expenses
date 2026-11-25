"""A stand-in for the Xero Accounting API: just the endpoints yoraito-core's Xero connector reads, with a small company in it.

It is a test double and a demo prop, not a copy of Xero: it knows the shapes the connector parses (organisation, currencies, tracking
categories, accounts, contacts, journals) and one write that Xero's own web page offers an accountant, importing a Manual Journal CSV,
so a test or a demo can play "the accountant imports the file". Nothing the product does uses that write.

Use it two ways: ``FakeXero().transport()`` is an ``httpx`` transport for in-process tests, and ``serve(fake, port)`` runs it as a
local HTTP server for a demo.
"""

from __future__ import annotations

import csv
import http.server
import io
import json
import threading
import urllib.parse
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import httpx

ORG = {"OrganisationID": "00000000-0000-0000-0000-0000000000a1", "Name": "Acme Corp (stand-in)", "LegalName": "Acme Corp (stand-in)",
       "BaseCurrency": "USD", "FinancialYearEndMonth": 12}

CHART = [  # code, name, Xero type, class
    ("200", "Sales", "REVENUE", "REVENUE"),
    ("310", "Cost of Goods Sold", "DIRECTCOSTS", "EXPENSE"),
    ("400", "Advertising", "EXPENSE", "EXPENSE"),
    ("6400", "Meals and Entertainment", "EXPENSE", "EXPENSE"),
    ("6510", "Travel - Local Transport", "EXPENSE", "EXPENSE"),
    ("6520", "Travel - Lodging", "EXPENSE", "EXPENSE"),
    ("6530", "Fuel and Vehicle", "EXPENSE", "EXPENSE"),
    ("6600", "Office Supplies", "EXPENSE", "EXPENSE"),
    ("820", "Old Software Subscriptions", "EXPENSE", "EXPENSE", "ARCHIVED"),
    ("2100", "Employee Reimbursements Payable", "CURRLIAB", "LIABILITY"),
    ("090", "Business Bank Account", "BANK", "ASSET"),
]


def _xero_date(day: str) -> str:
    stamp = datetime.fromisoformat(day).replace(tzinfo=timezone.utc)
    return f"/Date({int(stamp.timestamp() * 1000)}+0000)/"


class FakeXero:
    def __init__(self) -> None:
        self.accounts = []
        for row in CHART:
            code, name, kind, klass = row[:4]
            self.accounts.append({"AccountID": str(uuid.uuid5(uuid.NAMESPACE_DNS, "acct" + code)), "Code": code, "Name": name, "Type": kind,
                                  "Class": klass, "Status": row[4] if len(row) > 4 else "ACTIVE"})
        self.journals: list[dict] = []
        self.calls: list[str] = []
        self.token_ok = True
        self._lock = threading.Lock()

    # ── what the connector reads ──────────────────────────────────────────────────────────────────────────────
    def handle(self, method: str, path: str, params: dict[str, str], headers: dict[str, str]) -> tuple[int, dict]:
        with self._lock:
            self.calls.append(f"{method} {path}")
            if not headers.get("authorization", "").startswith("Bearer ") or not self.token_ok:
                return 401, {"Title": "Unauthorized", "Detail": "AuthenticationUnsuccessful"}
            if not headers.get("xero-tenant-id"):
                return 403, {"Message": "Forbidden"}
            name = path.rsplit("/", 1)[-1]
            page = int(params.get("page", "1") or 1)
            if name == "Organisation":
                return 200, {"Organisations": [ORG]}
            if name == "Currencies":
                return 200, {"Currencies": [{"Code": "USD", "Description": "United States Dollar"}]}
            if name == "Accounts":
                return 200, {"Accounts": self.accounts}
            if name in ("TrackingCategories", "Items"):
                return 200, {name: []}
            if name in ("Contacts", "Invoices", "CreditNotes", "BankTransactions", "Payments"):
                return 200, {name: []}
            if name == "Journals":
                offset = int(params.get("offset", "0") or 0)
                return 200, {"Journals": [j for j in self.journals if j["JournalNumber"] > offset][:100]}
            del page
            return 404, {"Message": f"{name} is not part of this stand-in"}

    # ── what an accountant does in Xero's own screens ─────────────────────────────────────────────────────────
    def import_manual_journal_csv(self, text: str) -> int:
        """Xero's Manual Journal import: rows with the same narration and date are one journal; amounts are signed. Returns how many."""
        reader = csv.DictReader(io.StringIO(text))
        groups: dict[tuple[str, str], list[dict]] = {}
        for row in reader:
            day, month, year = row["*Date"].split("/")
            groups.setdefault((row["*Narration"], f"{year}-{month}-{day}"), []).append(row)
        by_code = {a["Code"]: a for a in self.accounts}
        with self._lock:
            for (narration, day), rows in groups.items():
                number = len(self.journals) + 1
                lines = []
                for row in rows:
                    account = by_code[row["*AccountCode"]]  # an unknown code is rejected, as Xero rejects it
                    amount = Decimal(row["*Amount"])
                    lines.append({"JournalLineID": str(uuid.uuid4()), "AccountID": account["AccountID"], "AccountCode": account["Code"],
                                  "AccountType": account["Type"], "AccountName": account["Name"], "Description": row["Description"],
                                  "NetAmount": float(amount), "GrossAmount": float(amount), "TaxAmount": 0.0})
                self.journals.append({"JournalID": str(uuid.uuid4()), "JournalDate": _xero_date(day), "JournalNumber": number,
                                      "Reference": narration[:40], "SourceID": str(uuid.uuid4()), "SourceType": "MANJOURNAL",
                                      "JournalLines": lines})
            return len(groups)

    # ── ways to reach it ──────────────────────────────────────────────────────────────────────────────────────
    def transport(self) -> httpx.MockTransport:
        def respond(request: httpx.Request) -> httpx.Response:
            status, body = self.handle(request.method, request.url.path, dict(request.url.params),
                                       {k.lower(): v for k, v in request.headers.items()})
            return httpx.Response(status, json=body)

        return httpx.MockTransport(respond)


def serve(fake: FakeXero, port: int, on_import=None) -> http.server.ThreadingHTTPServer:
    """Run the stand-in on ``127.0.0.1:port``. ``POST /__import`` takes a Manual Journal CSV (the accountant's import)."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def _send(self, status: int, body: dict) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            url = urllib.parse.urlparse(self.path)
            if url.path in ("/", "/ui"):
                data = _page(fake).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            params = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
            status, body = fake.handle("GET", url.path, params, {k.lower(): v for k, v in self.headers.items()})
            self._send(status, body)

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/__import":
                return self._send(404, {"Message": "no such endpoint"})
            text = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8")
            try:
                count = fake.import_manual_journal_csv(text)
            except (KeyError, ValueError) as exc:
                return self._send(400, {"Message": f"import refused: {exc}"})
            if on_import:
                on_import(count)
            self._send(200, {"imported": count})

        def log_message(self, *args) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _page(fake: FakeXero) -> str:
    """A small screen standing in for Xero's Manual Journals page: import a CSV, see the journals. Clearly not Xero."""
    import html

    rows = "".join(
        f"<tr><td>{j['JournalNumber']}</td><td>{html.escape(j['Reference'])}</td><td>{len(j['JournalLines'])} lines</td>"
        f"<td>{sum(max(l['NetAmount'], 0) for l in j['JournalLines']):.2f}</td></tr>" for j in fake.journals)
    return f"""<!doctype html><meta charset="utf-8"><title>Books (stand-in for Xero)</title>
<style>body{{font:16px system-ui;margin:0;background:#f3f6f9;color:#14212b}}header{{background:#13b5ea;color:#fff;padding:14px 28px;font-weight:700;font-size:20px}}
main{{max-width:900px;margin:28px auto;padding:0 20px}}.card{{background:#fff;border:1px solid #d5dde3;border-radius:10px;padding:20px;margin-bottom:20px}}
.banner{{background:#fff4d6;border:1px solid #e8c76a;border-radius:8px;padding:10px 14px;margin-bottom:20px}}table{{width:100%;border-collapse:collapse}}
td,th{{text-align:left;padding:8px;border-bottom:1px solid #e5eaee}}button{{background:#13b5ea;color:#fff;border:0;border-radius:6px;padding:9px 16px;font-size:15px;cursor:pointer}}</style>
<header>Books &nbsp;·&nbsp; {html.escape(ORG['Name'])}</header>
<main><div class="banner"><b>Stand-in for Xero.</b> This page imitates only what the demo needs: importing a Manual Journal CSV and listing journals. It is not Xero.</div>
<div class="card"><h2 style="margin-top:0">Import manual journals</h2>
<input id="file" type="file" accept=".csv"> <button id="go" type="button">Import</button> <span id="msg"></span></div>
<div class="card"><h2 style="margin-top:0">Manual journals ({len(fake.journals)})</h2>
<table><tr><th>No.</th><th>Narration</th><th>Lines</th><th>Total</th></tr>{rows or '<tr><td colspan=4>None yet</td></tr>'}</table></div></main>
<script>document.getElementById('go').onclick=async()=>{{const f=document.getElementById('file').files[0];if(!f)return;
const r=await fetch('/__import',{{method:'POST',body:await f.text()}});const j=await r.json();
document.getElementById('msg').textContent=r.ok?('Imported '+j.imported+' journals'):j.Message;if(r.ok)setTimeout(()=>location.reload(),1500)}}</script>"""
