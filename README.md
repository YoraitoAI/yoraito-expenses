# PRD: yoraito-expenses

## Overview

**Product:** yoraito-expenses
**Alternative to:** Expensify
**Category:** Expense Management
**License:** MIT (open source)
**Status:** Draft
**Target Release:** v1.0.0

## Product Vision

yoraito-expenses is an open-source, local-first expense management tool with receipt OCR, approval workflows, and reimbursement tracking. No cloud upload of receipt images. No per-user fees. No data leaving the machine.

## Primary Value Proposition

- **Local Receipt OCR:** an ensemble of local OCR engines (Tesseract plus others) runs in the local daemon. Receipt images never leave the machine.
- **No Per-User Fees:** Free and open source. Expensify charges $5/user/month.
- **Approval Workflows:** Configurable multi-level approval chains with audit trails.
- **Reimbursement Tracking:** Full lifecycle from expense capture to reimbursement payment.
- **Evidence Trail:** Every expense has receipt, OCR result, category, approval chain, and reimbursement record.
- **AI Integration:** Embedded AI agent works with any model (local or cloud). AI proposes, code executes.

## AI Integration (Embedded AI Agent)

### What is the AI Agent?

The AI agent is the embedded intelligence layer that ships with every Yoraito micro-solution. AI helps users interact with the tool through natural language, proposes actions, explains results, and guides workflows.

### Model Flexibility

The AI agent works with **whatever model the user has configured**:
- **Local models:** Ollama, MLX (Apple Silicon), vLLM, llama.cpp
- **Cloud models:** OpenAI, Anthropic, Google, OpenRouter, or any OpenAI-compatible endpoint
- **No model lock-in:** The user chooses. AI adapts to the model's capabilities.

### AI Boundary (Non-Negotiable)

- **AI proposes, code executes.** The AI agent never calculates numbers.
- **No AI-generated numbers.** Every number comes from code/SQL, not the LLM.
- **Human approval for writes.** AI can propose writes but a human must approve.
- **Evidence trail.** Every AI action is logged with input, proposed action, approval status, execution result.
- **Fallback:** If no model is configured, AI features are disabled but the app works normally.

---

## Architecture

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                         YORAITO-EXPENSES ARCHITECTURE                       │
└─────────────────────────────────────────────────────────────────────────────┘

  ┌───────────────────────┐
  │ Receipt Image (Photo) │
  └───────────┬───────────┘
              │ Local upload (no cloud)
              ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│               LOCAL RUNTIME (Python daemon on 127.0.0.1)                    │
│                                                                             │
│ ┌───────────────────┐    ┌────────────────────┐    ┌─────────────────────┐ │
│ │ OCR ensemble      │    │ Categorization     │    │ Approval Engine     │ │
│ │ (local engines)   │    │ (vendor matching)  │    │ (configurable)      │ │
│ └───────────────────┘    └────────────────────┘    └─────────────────────┘ │
└──────────────────────────────────────┬──────────────────────────────────────┘
                                        │
                                        ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│        LOCAL STORAGE (hash-chained event log + Parquet snapshots)           │
│ path: ~/.yoraito-expenses/data/                                             │
└──────────────────────────────────────┬──────────────────────────────────────┘
                                        │
                                        ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                         MCP SERVER (localhost)                              │
│ Exposes expense operations as MCP tools with skills                          │
└──────────────────────────────────────┬──────────────────────────────────────┘
                                        │
                    ┌───────────────────┴───────────────────┐
                    ▼                                       ▼
┌──────────────────────────────────────┐┌─────────────────────────────────────┐
│ Web UI (React + Tailwind)            ││ CLI / MCP Client                    │
│ (Browser-based, local)               ││ (Claude, Cursor, OpenCode)          │
└──────────────────────────────────────┘└─────────────────────────────────────┘
```

## User Journeys

### Journey 1: Capture and submit an expense
1. Employee takes a photo of a receipt on their phone
2. Opens yoraito-expenses web UI
3. Uploads receipt image
4. OCR (local ensemble) extracts: vendor, amount, date, line items
5. Employee reviews and corrects OCR results
6. Selects category (auto-suggested based on vendor)
7. Adds project/department tags
8. Submits for approval
9. Manager receives notification
10. Manager approves or rejects with comment
11. If approved: expense moves to reimbursement queue
12. Finance schedules reimbursement (batch run)
13. Employee receives reimbursement

### Journey 2: Monthly expense report
1. Finance opens yoraito-expenses
2. Selects date range (e.g., last month)
3. Views expense summary by category, department, employee
4. Identifies top vendors and spending trends
5. Exports report to Excel/PDF with receipt images
6. Shares with CFO for review

### Journey 3: Budget tracking
1. Finance creates budget by category and department
2. As expenses are submitted, budget vs. actual updates in real-time
3. When budget reaches 80%, alert is sent
4. When budget reaches 100%, expenses require additional approval
5. Monthly budget variance report generated

### Journey 4: Mileage tracking
1. Employee enters trip: start location, end location, purpose
2. System calculates distance and reimbursement amount
3. Mileage expense created and submitted for approval
4. Approved mileage added to reimbursement queue

---

## Existing Open-Source to Extend (VERIFIED)

| Project | License | Stars | Last Updated | What it does | Usable? |
|---|---|---|---|---|---|
| Ledgerly | MIT | 0 | Aug 2026 | Personal budget tracker (no OCR, no approvals) | Barely - study only |
| Open-Cap-Format-OCF | Other | 195 | Nov 2026 | Open Cap Format standard | Study (standard, not code) |

### Build approach
Build from scratch. Ledgerly is a personal budget tracker with no OCR or approvals - not a usable base. Study its patterns but do not fork.

---

## Core Functional Requirements

### 1. Expense Capture (from Expensify)
- Receipt scanning: snap photo, forward to email, upload file, or text receipts (SmartScan OCR)
- One-click receipt scanning: transcribes merchant, date, amount, currency in seconds
- Mileage tracking (GPS or manual entry with rate calculation)
- Travel expenses: flights, hotels, cars, rail
- Manual entry (amount, vendor, date, category, description)
- Email ingestion (forward receipts to dedicated address)
- Multi-currency (currency per expense, exchange rate snapshot at entry time)

### 2. Expense Reports (from Expensify)
- Automatically create, submit, approve, and reimburse expenses
- Reports file themselves and sync with accounting
- Customizable workflows (approval chains by department, role, amount)
- Real-time policy checks (flag issues the moment they happen)
- Chat on every expense (clear up questions in real-time)
- Accounting sync (QuickBooks, Xero, Sage Intacct, NetSuite, Workday, Gusto)

### 3. Approval Workflow (from Expensify)
- Configurable approval chains (amount thresholds, categories, departments)
- Multi-level approval (employee → manager → finance → CFO)
- Auto-approve below threshold
- Rejection with reason and resubmission
- Delegation (out-of-office approval routing)
- Email/Slack notifications on submission and approval

### 4. Reimbursement (from Expensify)
- Reimbursement status tracking (pending, approved, scheduled, paid)
- Batch reimbursement runs (weekly/monthly)
- Payment method tracking (ACH, check, payroll, card)
- Next-day reimbursement (ACH direct deposit)
- Reimbursement reports (by employee, period, department)

### 5. Spend Management (from Expensify)
- Smart limits and approvals
- Visibility across every card and expense
- Budgets: set, track, manage budgets across teams and departments
- Financial reporting: tailored reports to analyze spend, identify trends

### 6. Travel Management (from Expensify)
- Book flights, hotels, cars, rail right in the app
- Every booking syncs with expenses
- Travel reimbursement: automatically match receipts to travel expenses

### 7. Corporate Card (from Expensify)
- Bring your own cards (BYOC) — no card switch required
- Unlimited virtual cards
- Cash back on purchases
- Smart limits and controls

### 8. Categorization
- Auto-categorize by vendor/merchant (name matching + MCC codes)
- Custom categories with color and icon
- Split expenses (one receipt → multiple categories)
- Project/client tagging
- Department/cost center tagging

### 9. Reporting
- Expense by category, project, employee, vendor, department
- Monthly/quarterly/yearly summaries
- Top vendors by spend
- Export to CSV/Excel/PDF (with receipt images attached)

### 10. Evidence
- Every expense has: receipt image, OCR result, category, approval chain, reimbursement record
- Exportable evidence pack (JSON/ZIP) for audit
- Hash of every record for integrity verification

## Technical Architecture Specifications

### Technology Stack

- **Base:** Python 3.11+ daemon (FastAPI), built on `yoraito-core` and laid out like `yoraito-dd`
- **OCR:** local ensemble in the daemon (Tesseract, plus RapidOCR and one more engine, chosen by benchmark); suggestions only, a person confirms every field
- **Storage:** append-only, hash-chained event log is the source of truth; current state is projected to Parquet snapshots (`yoraito_core.storage.SnapshotStore`) and queried with DuckDB
- **Money:** `Decimal` end to end, banker's rounding to the currency's minor unit; the exchange rate is kept with each expense
- **Frontend:** React + Tailwind
- **MCP Server:** Python, on `yoraito_core.mcp` (shared AI boundary and audited tools)
- **Desktop Wrapper (Optional):** Tauri v2

### Data Schema

> Design sketch. The implemented datasets (`yoraito_expenses.schemas`) follow `yoraito_core` conventions: `tenant_id`, `source_ref` on every row, `budgets.spent` removed (always computed), and the exchange rate stored per expense.

```sql
CREATE TABLE expenses (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    amount DECIMAL(18,4) NOT NULL,
    currency VARCHAR(3) DEFAULT 'USD',
    exchange_rate DECIMAL(18,6) DEFAULT 1.0,
    category_id TEXT,
    vendor TEXT,
    date DATE NOT NULL,
    description TEXT,
    receipt_path TEXT,
    ocr_result JSON,
    status TEXT DEFAULT 'draft',
    project_id TEXT,
    department TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE categories (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    color TEXT,
    icon TEXT,
    budget_limit DECIMAL(18,4),
    parent_id TEXT
);

CREATE TABLE approvals (
    id TEXT PRIMARY KEY,
    expense_id TEXT,
    approver_id TEXT NOT NULL,
    level INTEGER NOT NULL,
    status TEXT NOT NULL,
    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    comment TEXT
);

CREATE TABLE reimbursements (
    id TEXT PRIMARY KEY,
    expense_id TEXT,
    amount DECIMAL(18,4) NOT NULL,
    method TEXT,
    scheduled_date DATE,
    paid_date DATE,
    status TEXT DEFAULT 'pending',
    batch_id TEXT
);

CREATE TABLE budgets (
    id TEXT PRIMARY KEY,
    category_id TEXT,
    project_id TEXT,
    department TEXT,
    period TEXT NOT NULL,
    amount DECIMAL(18,4) NOT NULL,
    spent DECIMAL(18,4) DEFAULT 0.0
);

CREATE TABLE mileage (
    id TEXT PRIMARY KEY,
    expense_id TEXT,
    distance DECIMAL(10,2) NOT NULL,
    rate DECIMAL(10,4) NOT NULL,
    start_location TEXT,
    end_location TEXT
);
```

### Data Flow

```
[ Receipt Photo ]
       │
       │ 1. Local upload (no cloud)
       ▼
[ OCR ensemble (local engines) ]
       │
       │ 2. Extract: vendor, amount, date, line items
       ▼
[ Categorization Engine ]
       │
       │ 3. Auto-categorize by vendor name
       ▼
[ Approval Router ]
       │
       │ 4. Route based on amount/category/department
       ▼
[ Event log + Parquet snapshots ]
       │
       │ 5. Store expense + OCR result + approval chain
       ▼
[ MCP Server ]
       │
       │ 6. Expose as MCP tools for AI agents
       ▼
[ Evidence Export ]
       │
       │ 7. JSON/ZIP with receipt images + audit trail
```

## Security & Data Compliance

- **Local-First:** Receipt images never leave the machine. OCR runs locally in the daemon.
- **Zero Telemetry:** No usage data collected or transmitted.
- **No Cloud Dependency:** Works fully offline.
- **Data Ownership:** Parquet files are the single source of truth.
- **OCR Privacy:** Tesseract runs locally. No receipt images sent to cloud APIs.

## MCP Tools

- `expenses.capture` — capture expense from receipt/OCR or manual entry
- `expenses.categorize` — auto-categorize expense by vendor
- `expenses.approve` — route for approval
- `expenses.reimburse` — schedule reimbursement
- `expenses.report` — generate expense reports
- `expenses.export` — export with receipts (CSV/Excel/PDF/ZIP)
- `expenses.budget` — check budget vs. actual

## Skills

- `yoraito-expenses.md` — teaches AI agent the expense workflow: capture → categorize → approve → reimburse → report

## Development Roadmap

### Phase 1: Core
- [x] Data model + Parquet datasets, event log, state machine, approval policy (segregation of duties)
- [ ] Expense capture (upload + manual entry + email ingestion)
- [ ] OCR eval harness, then local OCR ensemble (Tesseract + RapidOCR + one more)
- [ ] Duplicate detection

### Phase 2: Workflow
- [ ] GL coding (auto-suggest + manual + split coding)
- [ ] Approval routing (configurable chains, multi-level)
- [ ] Reimbursement tracking (status, batch runs, payment methods)
- [ ] Budget tracking (real-time vs. actual)

### Phase 3: Polish
- [ ] Travel management (booking + expense sync)
- [ ] Corporate card (BYOC, virtual cards)
- [ ] Evidence export (JSON/ZIP with receipt images)
- [ ] MCP server + skills

### Phase 4: Launch
- [ ] Web UI (React + Tailwind)
- [ ] README + documentation
- [ ] Demo video
- [ ] Blog post
- [ ] Publish to GitHub + npm

## Success Metrics
- 500 GitHub stars in first month
- 50 active users
- 5 blog posts / demo videos / community mentions

## What We're NOT Building
- No corporate card issuance (use existing cards)
- No payment processing (use existing bank rails)
- No ERP integration (that's yoraito-erp's job)
- No AI that calculates numbers (AI proposes, code executes)
- No real-time collaboration (single-user first, multi-tenant in v2)
- No mobile app (responsive web first)
- No e-signing (use existing e-sign tools)
- No tax filing (use existing tax tools)

## Development

`yoraito-core` must be checked out next to this repo (`../yoraito-core`).

```bash
python -m venv .venv && .venv/Scripts/activate      # or source .venv/bin/activate
pip install -e ../yoraito-core[mcp] -e .[dev]
pytest
yoraito-expenses serve          # daemon on 127.0.0.1:8787; the per-install key lives in the OS keychain
yoraito-expenses verify         # check the audit trail's hash chain
```

Docker (loopback only, key from the environment):

```bash
YORAITO_EXPENSES_KEY=$(python -c "import secrets;print(secrets.token_urlsafe(32))") docker compose up --build
```

### Signing in as yourself (per-user sign-in)

By default the daemon is the single-machine setup: whoever can reach it says who they are (in the page, or in the
`X-Yoraito-User` and `X-Yoraito-Roles` headers), and that is not proof of anything. Set `YORAITO_EXPENSES_AUTH=users` and it
becomes real: people have accounts, sign in with a password, and **their roles come from the account store, never from the
request**. Headers are ignored, and the install key no longer opens the API.

```bash
yoraito-expenses user add alice --role admin       # the first administrator (the daemon must be stopped); the password is asked for
YORAITO_EXPENSES_AUTH=users yoraito-expenses serve
# then sign in at http://127.0.0.1:8787, and add everyone else on the Users page
```

In Docker, create the first administrator in a one-off container on the same volume, then start it:
`docker compose run --rm expenses yoraito-expenses user add alice --role admin`, then `YORAITO_EXPENSES_AUTH=users docker compose up`.

**Accounts.** An administrator adds people on the Users page, sets their roles (`manager`, `finance`, `cfo`, `admin`; everyone is an
employee), disables them (their session ends at once), resets a password, or unlocks a locked name. A new or reset account must
choose its own password before it can do anything else. At least one administrator always remains.
`yoraito-expenses user add|list|passwd|roles|disable|enable|unlock` does the same from the machine, and is how a locked-out
administrator gets back in. Passwords are asked for with a hidden prompt (or `--password-stdin`), never as an argument.

**Passwords and sessions.** Passwords are hashed with scrypt, 12 to 256 characters, with no composition rules (NIST SP 800-63B), and
the commonest passwords and the account name are refused; this is not a breach-list check. Five wrong attempts lock that name for 15
minutes, doubling up to a day, for real and made-up names alike so locking reveals nothing, and a wrong password, an unknown name and a
disabled account all read the same. A session lasts 12 hours or 2 idle hours, uses an HttpOnly, SameSite=Strict cookie, is stored only
as a hash, and is re-checked against the account on every request, so a role change or a disabling applies at once. Changing your
password signs you out everywhere else.

**What people can read.** Signing in is not enough on its own, so reads are scoped. You always see your own expenses and nobody else
sees your drafts. Managers, finance, the CFO and admins also see everyone's *submitted* expenses, because approving and paying need
that; employees see only their own. A delegate holds the delegated role while it lasts. Budgets are for managers and above, payment
batches for finance, CFO and admin, and everything that adds up (the summary, the spend report, the CSV, Excel and PDF exports) is
computed from what you may see. A receipt is readable by whoever uploaded it and by anyone who may read an expense that uses it; a
duplicate of someone else's receipt is still flagged, without saying whose.

**Reaching it by a name.** Only `127.0.0.1` and `localhost` are accepted by default. To serve a team, put the daemon behind an HTTPS
proxy and set `YORAITO_EXPENSES_ALLOWED_HOSTS=expenses.example.com` and `YORAITO_EXPENSES_COOKIE_SECURE=1`; a host that is not this
computer without secure cookies stops startup, because a session cookie that could cross a network in clear text is a stolen session.

**Two-factor sign-in.** A second step when signing in: a 6-digit code from any authenticator app (Google Authenticator, Microsoft
Authenticator, 1Password, Authy), standard TOTP (RFC 6238). Anyone can turn it on from their account page; **roles that approve and
pay (admin, finance, CFO) are required to**, and until they have set it up they can do nothing else. Change that with
`YORAITO_EXPENSES_MFA_REQUIRED_ROLES` (comma separated; set it empty to require it of nobody). Setup shows the key to type into the app
(or a link to open on the phone) and then **10 one-time recovery codes, shown once**, for a lost phone. The password alone never
opens a session for an account that has it: it earns a short-lived challenge that only a correct code redeems, a code works once
(a code just used, or seen over a shoulder, is worthless), and wrong codes count against the same lockout as wrong passwords.
Secrets are stored encrypted (AES-256-GCM, bound to the account, keyed from the install key), never in the clear; recovery codes only as
hashes. Turning it off, or making new recovery codes, needs the password and a current code, and a required role cannot turn it off.

*Lost phone and recovery codes:* an administrator presses **Reset two-factor** on the Users page, or the operator runs
`yoraito-expenses user mfa-reset NAME`; the person is signed out and sets it up again. *Changing or losing the install key makes every
stored secret unreadable*, so everyone with two-factor on must be reset, and everyone is signed out: keep the key.

**Access tokens.** A program (an AI client, a script) can act as you without your password. On your **account page**, create a
token: a name, what it may do, and how long it lasts (90 days by default, 365 at most). It is shown once and only its hash is kept.

| Scope | What it can do |
|---|---|
| **Read only** | Look at what you can see. Nothing else. |
| **Read and propose** | Look, and record a *proposal* (`POST /api/proposals`), which does nothing until you approve it. The one an AI client needs. |
| **Full access** | Anything you can do on the web, except what is below. Not offered if your role requires two-factor sign-in, because a token would sidestep it. |

Whatever the scope, **a token can never** create or revoke tokens, change a password, touch two-factor sign-in, or manage accounts, so a
stolen token cannot make itself permanent or lock you out. It always acts as your account *as it is now*: disable the account or change
its roles and the token follows at once, and it sees only what you see. Changing your password, an administrator resetting it or your
two-factor, or disabling the account ends **all** your tokens. Send it as `Authorization: Bearer yxp_...`. At most ten are live per
person, and each shows when it was last used, so a forgotten one is easy to spot.

**Not here yet.** A QR code at setup (the key and the link are shown; a QR is a small follow-up), email password reset, and a team
structure (so a manager sees only their reports). Failure counters live in memory, so a restart clears them.

### Accounting journals

Finance turns approved expenses into **journal entries** an accountant imports, from **Accounting** in the navigation. Each expense
is one entry: a debit to the GL account of its category (one debit per split line) and a credit to your payable account. Set that
account with `YORAITO_GL_PAYABLE` (for example your employee reimbursements payable account); until it is set, nothing can be created.
Amounts are in the base currency, and a split expense is allocated from its base amount, so every entry balances to the cent.

- **Posted once.** A journal records which expenses it holds; the next one starts with what has not been exported, so nothing is
  booked twice. Downloading an old journal gives exactly the same file, even if a category has been recoded since.
- **Nothing guessed.** An approved expense whose category has no GL account is left out and listed, and stays waiting until the
  category is coded. It is never posted to a made-up account.
- **Formats:** plain **CSV** (one line per posting), **Xero** manual journal import, and **QuickBooks** IIF general journal. Choose
  a date range if you close by period. Dates default to the style each product expects (Xero day/month/year, QuickBooks
  month/day/year); add `?date_format=iso|dmy|mdy` to a download to change it to match your regional settings.
- **Safe to open:** account codes use a fixed alphabet, and free text has control characters removed and a leading `=`, `+`, `-` or `@`
  defused, so a vendor name cannot inject a formula, a column or a line.
- Finance, CFO and admin only. Each export is an entry in the audit trail.

The Xero and QuickBooks layouts follow those products' published import templates but **have not been tried against a live company
file**: import a small journal first. Not built: pushing entries straight into an accounting system through its API (that needs
connector write support in `yoraito-core`), tax codes (every line is "Tax Exempt"), and expenses paid by a company card posting to a
card clearing account instead of the payable account.

### Connect an AI client (MCP)

```bash
pip install -e .[mcp]
yoraito-expenses serve                      # the daemon must be running
```

```json
{ "mcpServers": { "yoraito-expenses": {
    "command": "yoraito-expenses-mcp",
    "env": { "YORAITO_MCP_USER": "alice" } } } }
```

With per-user sign-in on (`YORAITO_EXPENSES_AUTH=users`) the install key opens nothing, so use an access token instead: create a
**Read and propose** token on your account page and give it to the client as `YORAITO_EXPENSES_TOKEN` (no `YORAITO_MCP_USER` needed).
The client then acts as you, sees only what you see, and the daemon itself refuses anything beyond reading and proposing.

```json
{ "mcpServers": { "yoraito-expenses": {
    "command": "yoraito-expenses-mcp",
    "env": { "YORAITO_EXPENSES_TOKEN": "yxp_..." } } } }
```

The AI can read expenses, budgets, spend totals and category suggestions, and can *propose* a new draft expense or a
change to a draft. A proposal does nothing until the person it is for approves it
(`POST /api/proposals/{id}/approve`). There is no tool to submit, approve, schedule or pay anything.

### Open the web interface

```bash
yoraito-expenses serve        # in one terminal
yoraito-expenses open         # in another: opens your browser, already signed in
```

`open` asks the running daemon for a one-time login link (it works once and expires in a minute) and the browser trades
it for a session cookie. The install key never appears in a URL or in the page's JavaScript. Use `--no-browser` to print
the link instead.

### Build the web interface

The interface (React, Tailwind, TypeScript) lives in `frontend/` and builds into the Python package, where the daemon
serves it. The Docker image builds it for you; locally:

```bash
cd frontend
npm ci
npm test            # unit tests for money formatting, identity and routing
npm run build       # writes src/yoraito_expenses/static (git-ignored)
```

Develop against the built UI that the daemon serves (`npm run build -- --watch`, then `yoraito-expenses open`): the
daemon only trusts its own origin, so the Vite dev server on another port cannot sign in.

## Yoraito Core

Pin `7f1ef75`. Move path handling to `yoraito_core.paths`, storage to `yoraito_core.storage`, and file reading to `yoraito_core.files`. Keep OCR, the approval UI and the expense rules. See `yoraito-core/docs/ADOPTION.md` and `docs/GENERICITY.md`.
