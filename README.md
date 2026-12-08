# yoraito-expenses

Local-first expense management: receipt capture, local OCR, approval chains, reimbursement tracking,
budgets, trips and accounting journals. No per-user fees, no cloud upload of receipt images, no data
leaving the machine.

**Status: alpha.** The app is usable with sample data and real receipts, but every approval, payment
and accounting output must be checked before it is relied on.

## What it does

- **Receipts:** upload an image or PDF. Local OCR extracts vendor, date, amount, tax and line items;
  every field is a suggestion with its evidence, and a person confirms it.
- **Expenses:** draft, submit, approve, reject, schedule and pay. The state machine refuses an
  invalid step; segregation of duties prevents self-approval and one person approving two levels.
- **Approvals and budgets:** approval routing by amount, policy and budget; committed, pending and
  remaining budget; warnings and blocks.
- **Reimbursements:** scheduled batches and payment status.
- **Reports:** CSV, Excel and a printable PDF with receipt images.
- **Trips** and **card statements** as supporting records.
- **Accounting:** read-only links to accounting systems, journal previews and an export; nothing is
  posted automatically.
- **MCP:** read tools and proposal-only write tools for Claude, Cursor and other MCP clients. The AI
  cannot approve, pay or post anything.

## What it does not do

- It does not book travel or import live card feeds; those need a provider and an agreement.
- It does not post journals straight into an accounting system through its API.
- It does not provide statutory tax advice.
- It is not a multi-tenant cloud service. The default is one computer, one install key.

## Install and run from source

You need Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync --extra ocr --extra pdf --extra excel --extra ai
uv run yoraito-expenses serve
```

Open the address the command prints, or:

```bash
uv run yoraito-expenses open
```

Receipt OCR needs the `ocr` extra; the app works without it for manual entry. The AI help is off
unless `YORAITO_EXPENSES_AI` is set.

### Windows desktop app

The Windows installer is built from `desktop/` with the same local daemon and web interface. It
installs for the current user and keeps data under `%USERPROFILE%\.yoraito\expenses`.

## Data

- `~/.yoraito/expenses/` contains the hash-chained event log, receipts, previews, scans and settings.
- Projections go to the shared `~/.yoraito/storage` so other Yoraito tools can read them.
- The event log is the source of truth. Every change is an event; the current expense is a replay.
- Receipts are stored by content hash and never edited.

## Sign-in modes

- **Single machine (default):** the install key opens the daemon. The UI lets the person at this
  computer choose who they are acting as, for approvals and segregation of duties.
- **Per-user sign-in:** set `YORAITO_EXPENSES_AUTH=users`; accounts, roles, password hashes and
  optional two-factor sign-in are managed in the Users page. Use the single-machine mode only on a
  computer you trust.

## Development

```bash
uv sync --extra dev --extra ocr --extra pdf --extra excel
uv run --frozen --no-sync pytest -q
cd frontend && npm ci && npm run build
```

The user and operator guide is [docs/USER_GUIDE.md](docs/USER_GUIDE.md). Design decisions are in
[docs/decisions.md](docs/decisions.md); OCR measurements are in [docs/ocr-benchmark.md](docs/ocr-benchmark.md).

## MCP server in the desktop install

The Windows installer also ships `yoraito-expenses-mcp.exe` at
`%LOCALAPPDATA%\Programs\Yoraito Expenses\resources\mcp\yoraito-expenses-mcp.exe`. The release page carries the same
binary and its SHA-256. Add it as a local stdio MCP server.

It reads and writes the same `~/.yoraito/expenses` data as the app. The Claude suite serves the
same tools through `yoraito-mcp`; this standalone binary is for YoraitoWork, Cursor and other
MCP clients.

## License

AGPL-3.0-only. See [LICENSE](LICENSE).

This tool assists with expense records and approvals. It is not an accounting, tax or legal advisor.
