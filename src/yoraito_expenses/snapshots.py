"""Write the current expense state to Parquet snapshots, for SQL, reports and other Yoraito tools.

The event log is the truth; these datasets are a read-optimised projection of
it. ``SnapshotStore`` skips a write whose content matches the latest snapshot,
so calling this often is cheap.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timezone

import pyarrow as pa
from yoraito_core.ledger import to_table
from yoraito_core.storage import SnapshotStore

from . import schemas  # noqa: F401  (importing registers the expense datasets in yoraito_core)
from .budgets import replay_budgets
from .categories import replay_categories
from .service import replay


def _ts(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value).astimezone(timezone.utc) if value else None


def _date(value) -> date | None:
    if value is None or isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def project(events: list[dict], tenant_id: str) -> dict[str, list[dict]]:
    """Rows for each dataset, derived from the events."""
    rows: dict[str, list[dict]] = {name: [] for name in ("expenses", "expense_splits", "expense_approvals",
                                                          "expense_reimbursements", "expense_budgets",
                                                          "expense_categories")}
    for c in replay_categories(events)[0].values():
        rows["expense_categories"].append({
            "tenant_id": tenant_id, "category_id": c["category_id"], "name": c["name"], "parent_id": c["parent_id"],
            "gl_account_code": c["gl_account_code"], "color": c["color"], "icon": c["icon"],
            "limit_amount": c["limit_amount"], "source_ref": f"event-log:{c['category_id']}#{c['seq']}"})
    for b in replay_budgets(events).values():
        rows["expense_budgets"].append({
            "tenant_id": tenant_id, "budget_id": b["budget_id"], "category_id": b["category_id"],
            "project_id": b["project_id"], "department": b["department"], "period": b["period"],
            "amount": b["amount"], "currency": b["currency"] or "USD",
            "source_ref": f"event-log:{b['budget_id']}#{b['seq']}"})
    for exp in replay(events).values():
        ref = f"event-log:{exp['id']}#{exp['events']}"
        rows["expenses"].append({
            "tenant_id": tenant_id, "expense_id": exp["id"], "user_id": exp["owner"], "status": exp["status"],
            "expense_date": _date(exp["date"]), "vendor": exp.get("vendor"), "description": exp.get("description"),
            "category_id": exp.get("category_id"), "project_id": exp.get("project_id"),
            "department": exp.get("department"), "amount": exp["amount"], "currency": exp["currency"],
            "fx_rate": exp["fx_rate"], "base_amount": exp["base_amount"], "base_currency": exp["base_currency"],
            "receipt_sha256": exp.get("receipt_sha256"),
            "ocr_result": json.dumps(exp["ocr_result"], sort_keys=True) if exp.get("ocr_result") else None,
            "batch_id": exp.get("batch_id"), "created_at": _ts(exp["created_at"]),
            "updated_at": _ts(exp["updated_at"]), "source_ref": ref})
        for n, line in enumerate(exp.get("splits") or [], 1):
            rows["expense_splits"].append({"tenant_id": tenant_id, "expense_id": exp["id"], "line_no": n,
                                           "category_id": line.get("category_id"),
                                           "project_id": line.get("project_id"), "amount": line["amount"],
                                           "source_ref": ref})
        for a in exp["approvals"]:
            rows["expense_approvals"].append({
                "tenant_id": tenant_id, "expense_id": exp["id"], "level": a["level"], "role": a["role"],
                "approver_id": a["approver"], "status": "approved", "decided_at": _ts(a["ts"]),
                "comment": a.get("comment"), "source_ref": ref})
        if exp["status"] == "rejected":
            rows["expense_approvals"].append({
                "tenant_id": tenant_id, "expense_id": exp["id"], "level": len(exp["approvals"]) + 1,
                "role": exp["levels"][len(exp["approvals"])], "approver_id": exp["rejected_by"],
                "status": "rejected", "decided_at": _ts(exp["updated_at"]), "comment": exp.get("reject_reason"),
                "source_ref": ref})
        if exp.get("batch_id"):
            rows["expense_reimbursements"].append({
                "tenant_id": tenant_id, "expense_id": exp["id"], "batch_id": exp["batch_id"],
                "amount": exp["base_amount"], "currency": exp["base_currency"], "method": exp.get("method"),
                "scheduled_date": _date(exp.get("scheduled_date")), "paid_date": _date(exp.get("paid_date")),
                "payment_reference": exp.get("payment_reference"),
                "status": "paid" if exp["status"] == "paid" else "scheduled", "source_ref": ref})
    return rows


def sync(store: SnapshotStore, tenant_id: str, events: list[dict]) -> dict[str, tuple[str, bool]]:
    """Write every projected dataset. Returns ``{dataset: (snapshot_id, created)}``."""
    result = {}
    for dataset, rows in project(events, tenant_id).items():
        table: pa.Table = to_table(dataset, rows)
        info, created = store.write(tenant_id, dataset, table)
        result[dataset] = (info.snapshot_id, created)
    return result
