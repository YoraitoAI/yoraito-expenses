"""Expense datasets, in the same Parquet snapshot storage as every Yoraito tool.

They follow yoraito_core's conventions: ``tenant_id`` first, ``DECIMAL(18,4)``
amounts, and a ``source_ref`` on every row saying where it came from (here, the
event that produced it). Importing this module registers them in
``yoraito_core.ledger.DATASETS``, which is what ``SnapshotStore`` reads schemas
from. (A public ``register_dataset`` in core would be cleaner; until then this
registers by name and refuses to overwrite a core dataset.)
"""

from __future__ import annotations

import pyarrow as pa
from yoraito_core.ledger import AMOUNT, DATASETS, RATE, TIMESTAMP

_S = pa.string()

EXPENSES = pa.schema([
    pa.field("tenant_id", _S, nullable=False),
    pa.field("expense_id", _S, nullable=False),
    pa.field("user_id", _S, nullable=False),
    pa.field("status", _S, nullable=False),
    pa.field("expense_date", pa.date32(), nullable=False),
    pa.field("vendor", _S),
    pa.field("description", _S),
    pa.field("category_id", _S),
    pa.field("project_id", _S),
    pa.field("department", _S),
    pa.field("amount", AMOUNT, nullable=False),  # in the expense's own currency
    pa.field("currency", _S, nullable=False),
    pa.field("fx_rate", RATE, nullable=False),  # rate kept at entry time
    pa.field("base_amount", AMOUNT, nullable=False),
    pa.field("base_currency", _S, nullable=False),
    pa.field("receipt_sha256", _S),
    pa.field("ocr_result", _S),  # JSON text: every engine's output and the reconciliation
    pa.field("batch_id", _S),
    pa.field("created_at", TIMESTAMP),
    pa.field("updated_at", TIMESTAMP),
    pa.field("source_ref", _S, nullable=False),
])

EXPENSE_SPLITS = pa.schema([
    pa.field("tenant_id", _S, nullable=False),
    pa.field("expense_id", _S, nullable=False),
    pa.field("line_no", pa.int32(), nullable=False),
    pa.field("category_id", _S),
    pa.field("project_id", _S),
    pa.field("amount", AMOUNT, nullable=False),
    pa.field("source_ref", _S, nullable=False),
])

EXPENSE_APPROVALS = pa.schema([
    pa.field("tenant_id", _S, nullable=False),
    pa.field("expense_id", _S, nullable=False),
    pa.field("level", pa.int32(), nullable=False),
    pa.field("role", _S, nullable=False),
    pa.field("approver_id", _S, nullable=False),
    pa.field("status", _S, nullable=False),  # approved or rejected
    pa.field("decided_at", TIMESTAMP),
    pa.field("comment", _S),
    pa.field("source_ref", _S, nullable=False),
])

EXPENSE_REIMBURSEMENTS = pa.schema([
    pa.field("tenant_id", _S, nullable=False),
    pa.field("expense_id", _S, nullable=False),
    pa.field("batch_id", _S),
    pa.field("amount", AMOUNT, nullable=False),  # base currency
    pa.field("currency", _S, nullable=False),
    pa.field("method", _S),  # ach, check, payroll, card
    pa.field("scheduled_date", pa.date32()),
    pa.field("paid_date", pa.date32()),
    pa.field("payment_reference", _S),
    pa.field("status", _S, nullable=False),  # scheduled or paid
    pa.field("source_ref", _S, nullable=False),
])

EXPENSE_CATEGORIES = pa.schema([
    pa.field("tenant_id", _S, nullable=False),
    pa.field("category_id", _S, nullable=False),
    pa.field("name", _S, nullable=False),
    pa.field("parent_id", _S),
    pa.field("gl_account_code", _S),
    pa.field("color", _S),
    pa.field("icon", _S),
    pa.field("limit_amount", AMOUNT),
    pa.field("source_ref", _S, nullable=False),
])

EXPENSE_BUDGETS = pa.schema([
    pa.field("tenant_id", _S, nullable=False),
    pa.field("budget_id", _S, nullable=False),
    pa.field("category_id", _S),
    pa.field("project_id", _S),
    pa.field("department", _S),
    pa.field("period", _S, nullable=False),  # e.g. 2026-11 or 2026-Q4
    pa.field("amount", AMOUNT, nullable=False),
    pa.field("currency", _S, nullable=False),
    # No "spent" column: it is always computed from expenses, so it cannot drift.
    pa.field("source_ref", _S, nullable=False),
])

EXPENSE_MILEAGE = pa.schema([
    pa.field("tenant_id", _S, nullable=False),
    pa.field("expense_id", _S, nullable=False),
    pa.field("distance", pa.decimal128(10, 2), nullable=False),
    pa.field("unit", _S, nullable=False),  # km or mi
    pa.field("rate", pa.decimal128(10, 4), nullable=False),  # the rate in force on the trip date
    pa.field("start_location", _S),
    pa.field("end_location", _S),
    pa.field("source_ref", _S, nullable=False),
])

EXPENSE_DATASETS: dict[str, pa.Schema] = {
    "expenses": EXPENSES,
    "expense_splits": EXPENSE_SPLITS,
    "expense_approvals": EXPENSE_APPROVALS,
    "expense_reimbursements": EXPENSE_REIMBURSEMENTS,
    "expense_categories": EXPENSE_CATEGORIES,
    "expense_budgets": EXPENSE_BUDGETS,
    "expense_mileage": EXPENSE_MILEAGE,
}


def register() -> None:
    for name, schema in EXPENSE_DATASETS.items():
        existing = DATASETS.get(name)
        if existing is not None and not existing.equals(schema):
            raise RuntimeError(f"dataset {name!r} already exists in yoraito_core with a different schema")
        DATASETS[name] = schema


register()
