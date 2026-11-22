# Architecture decisions

Why yoraito-expenses is built the way it is. Each decision is short on purpose; the code PRs link back here.

## D1. A Python daemon on `yoraito-core`, laid out like `yoraito-dd`

The first PRD draft said React + TypeScript with tesseract.js in the browser. Every other local-first Yoraito tool
is Python on `yoraito-core` (storage, loopback API guard, keychain, MCP scaffold, connectors), so we reuse that
instead of rebuilding it in a second language. The web UI stays React + Tailwind and talks to the daemon.

## D2. An append-only event log is the source of truth; Parquet is a projection

Expense state changes constantly (submit, approve, reject, schedule, pay). Parquet snapshots are immutable and
suit whole-dataset writes, not a stream of small edits, and the PRD's "Parquet is the source of truth" would mean
rewriting files on every approval click.

So: every change is one event in a hash-chained JSONL log (each line holds the SHA-256 of the previous one). The
current state of an expense is a replay of its events. For SQL, reports and other Yoraito tools, the state is
projected into `yoraito_core` snapshot datasets (`expenses`, `expense_approvals`, ...). A failed log write raises:
an action whose evidence could not be recorded does not count as done.

## D3. Money is `Decimal`, rounded to the currency's minor unit

No floats anywhere (`yoraito_core.money.parse_amount` already refuses them). Rounding is banker's rounding to the
currency's minor unit (JPY 0, USD 2, KWD 3). A split expense is allocated so its lines add up to the receipt
exactly; the remainder goes to the largest line. The exchange rate is stored *with the expense* at entry time, so
later rate changes never alter a submitted claim. `budgets.spent` is deliberately not a column: it is always
computed from expenses, so it cannot drift.

## D4. Control rules are pure functions, enforced before anything is written

The lifecycle (`draft -> submitted -> approved -> scheduled -> paid`) is an explicit state machine; any transition
not listed is refused. Routing (how many approval levels) depends only on amount, policy and budget position.
Segregation of duties is enforced in the domain layer, not the UI:

- nobody approves their own expense;
- one person cannot approve two levels of the same expense;
- the person who pays cannot be the owner or one of the approvers.

A refused action leaves no event behind. Single-person installs can switch the rule off in `Policy`.

## D5. The daemon is a guarded localhost API

It uses `yoraito_core.localapi.LocalGuard` (Host allowlist, Origin check, per-install key) like the other tools.
Who is acting comes from request headers for now; that is acceptable while every call already needs the install
key and the daemon is single-machine. Real per-user sign-in is an open question (below).

## D6. OCR runs natively in the daemon, as an ensemble, and only ever suggests

Receipts still never leave the machine, but running engines in the daemon (not in the browser) lets us run several
and compare them. Engines return text; deterministic rules extract fields; a reconciler picks between engines and
uses arithmetic (`subtotal + tax + service - discount = total`) as the tiebreaker. The result is a suggestion with
a confidence and its evidence. A person confirms every field. We measure before trusting: an evaluation harness
reports accuracy and, more importantly, how often "high confidence" is actually right.

## D7. The AI boundary is unchanged

AI proposes, code executes; every number comes from code or SQL; writes need a human. The MCP layer (a later PR)
reuses `yoraito_core.mcp` for the shared rules and the audited tool wrapper.

## Open questions

- Multi-user sign-in: headers today; a shared daemon on a LAN would need real authentication.
- Policy is code defaults; there is no config file or UI yet. Budgets and categories datasets exist but nothing
  writes them yet.
- `yoraito_core` has no public way to register extra datasets; `schemas.py` adds to its `DATASETS` dict. A
  `register_dataset()` upstream in core would be cleaner.
- Replay reads the whole log on every action. Fine at v1 scale; cached state will be needed before the log gets
  large.

## The PR series

1. This PR: PRD alignment and decisions.
2. Domain core: money, state machine, policy.
3. Event log and expense service.
4. Parquet snapshot datasets.
5. Local daemon, CLI and Docker.
6. OCR: amount parsing, field extraction and reconciliation.
7. OCR: engines, preprocessing and the `ocr` command.
8. OCR: benchmark harness and results.
