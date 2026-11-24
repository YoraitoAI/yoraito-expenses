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

Docker (loopback only, key from the environment; `YORAITO_EXPENSES_PORT=8800` publishes it on another port):

```bash
YORAITO_EXPENSES_KEY=$(python -c "import secrets;print(secrets.token_urlsafe(32))") docker compose up --build
```

### AI help reading receipts (optional, off by default)

After OCR, a person can click **Ask the AI model to read it**. A model reads the receipt's OCR text and suggests the
vendor, date, total, currency and category. It is a suggestion like OCR is: low confidence, marked as machine-made, and
a person confirms every field. Nothing is saved, approved or paid by it.

**Local or cloud is the company's choice, made in configuration. The default is neither: with no setting, no model is
ever called and the interface does not offer it.**

| Setting | Meaning |
|---|---|
| `YORAITO_EXPENSES_AI=off` (or unset) | No AI. |
| `YORAITO_EXPENSES_AI=local` | The model must run on this computer (Ollama on localhost, or any loopback URL). A cloud or LAN address is refused at startup, so "local" means the receipt text stays here. |
| `YORAITO_EXPENSES_AI=cloud` | Any provider yoraito-core supports. The company is choosing to send *redacted receipt text* to that provider. |
| `YORAITO_EXPENSES_LLM_MODEL` | Required, for example `qwen2.5:3b`. |
| `YORAITO_EXPENSES_LLM_PROVIDER` | `ollama` (local default), `openai`, `anthropic`, `openai-compatible`. |
| `YORAITO_EXPENSES_LLM_BASE_URL`, `YORAITO_EXPENSES_LLM_API_KEY` | For a non-default server, and for cloud providers. Never shown in the interface. |
| `YORAITO_EXPENSES_AI_MAX_USD` | Optional spend ceiling for a run of the daemon. |

```bash
pip install -e .[ai]                       # the HTTP client for the model server
ollama pull qwen2.5:3b
YORAITO_EXPENSES_AI=local YORAITO_EXPENSES_LLM_MODEL=qwen2.5:3b yoraito-expenses serve
```

What is sent, and what is done with the answer:

- Only the OCR **text**, never the image. Card numbers, tokens and keys are redacted first (yoraito-core's boundary),
  the text is truncated, and the reply is capped in tokens. Only the configured provider and model are allowed.
- The prompt says the receipt text is data, not instructions, and the reply can only be five known fields; the model has
  no tools.
- Each field is validated and checked against the receipt: an amount that is not in the text, or a vendor that shares no
  word with it, is discarded. The amount is copied as printed and read with the same separator rules as OCR
  (`46.000` and `46,000` are both 46000).
- **The model never overrides OCR.** It fills what OCR left blank; where it disagrees with OCR it is offered only as an
  alternative, labelled as differing. This matters because a small model can obey an instruction printed on a receipt,
  and grounding cannot catch a number the receipt itself contains.
- Every use is recorded in the audit log (who, which provider and model, whether it was local, how much text, which fields
  came back) but never the receipt text or the reply.

**In Docker**, a model on the host computer is not loopback to the container, so `local` refuses it (with a message saying
so). The two ways to use one: run the model server inside the same container, or set `YORAITO_EXPENSES_AI=cloud` with
`YORAITO_EXPENSES_LLM_BASE_URL=http://host.docker.internal:11434`. The text still goes only to your own machine, but the
daemon cannot know that, so the interface says "cloud provider" (it errs toward telling people more, not less). Checked in
the real image against a host Ollama.

**Measure your model before you rely on it.** `yoraito-expenses ai-eval dataset.parquet` runs the real OCR and your
configured model on the labelled CORD receipts and reports total accuracy, rescues and disagreements. On 95 labelled
receipts, `qwen2.5:3b` on a laptop CPU (about 1.5 s a call) read the total correctly on 66% of receipts (80% of those it
answered, and 16 answers were discarded by the receipt-text check), against 92% for the OCR ensemble; it fixed 1 receipt
OCR got wrong and gave a different total on 13 where OCR was right. So with a model that small the AI is a second opinion,
a fallback when OCR reads nothing, and a source of vendor, date and category suggestions (which the benchmark cannot
score), not a better reader of totals than OCR. A larger model may do better; run `ai-eval` and see.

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
