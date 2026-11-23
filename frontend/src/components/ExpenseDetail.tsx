import { useEffect, useState } from "react";
import { api } from "../api";
import { formatDate, formatMoney } from "../format";
import type { Identity } from "../identity";
import type { Expense } from "../types";
import { ActionPanel } from "./ActionPanel";
import { StatusBadge } from "./StatusBadge";

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex gap-4 border-t border-slate-100 py-2 text-sm">
      <dt className="w-32 shrink-0 text-slate-500">{label}</dt>
      <dd className="min-w-0 break-words">{children || <span className="text-slate-400">—</span>}</dd>
    </div>
  );
}

export function ExpenseDetail({ id, identity, segregation }: { id: string; identity: Identity; segregation: boolean }) {
  const [expense, setExpense] = useState<Expense | null>(null);
  const [version, setVersion] = useState(0); // bumped after an action, to reload the expense
  const [error, setError] = useState("");

  useEffect(() => {
    let current = true;
    setExpense(null);
    setError("");
    api<Expense>(`/api/expenses/${encodeURIComponent(id)}`, identity)
      .then((data) => current && setExpense(data))
      .catch((e: Error) => current && setError(e.message));
    return () => {
      current = false;
    };
  }, [id, identity.user, version]);

  return (
    <section>
      <a className="text-sm text-blue-700 hover:underline" href="#/">
        ← All expenses
      </a>
      {error && <p className="mt-4 rounded bg-red-50 p-3 text-sm text-red-800">{error}</p>}
      {!error && !expense && <p className="mt-4 text-sm text-slate-500">Loading…</p>}
      {expense && (
        <div className="mt-3 rounded-lg bg-white p-5 shadow-sm">
          <div className="flex items-start justify-between gap-4">
            <div>
              <h2 className="text-xl font-semibold">{expense.vendor || "(no vendor)"}</h2>
              <p className="text-2xl tabular-nums">{formatMoney(expense.amount, expense.currency)}</p>
              {expense.currency !== expense.base_currency && (
                <p className="text-sm text-slate-500">
                  {formatMoney(expense.base_amount, expense.base_currency)} at {expense.fx_rate}
                </p>
              )}
            </div>
            <StatusBadge status={expense.status} />
          </div>

          {expense.flags.length > 0 && (
            <ul className="mt-4 space-y-1 rounded bg-amber-50 p-3 text-sm text-amber-900">
              {expense.flags.map((f) => (
                <li key={f}>⚠ {f}</li>
              ))}
            </ul>
          )}
          {expense.status === "rejected" && expense.reject_reason && (
            <p className="mt-4 rounded bg-red-50 p-3 text-sm text-red-800">Rejected: {expense.reject_reason}</p>
          )}

          <dl className="mt-4">
            <Row label="Date">{formatDate(expense.date)}</Row>
            <Row label="Owner">{expense.owner}</Row>
            <Row label="Category">{expense.category_id}</Row>
            <Row label="Department">{expense.department}</Row>
            <Row label="Project">{expense.project_id}</Row>
            <Row label="Description">{expense.description}</Row>
            <Row label="Receipt">
              {expense.receipt_sha256 && (
                <a className="text-blue-700 hover:underline" href={`/api/receipts/${expense.receipt_sha256}/file`} target="_blank" rel="noreferrer">
                  {expense.receipt_sha256.slice(0, 12)}…
                </a>
              )}
            </Row>
            {expense.method && (
              <Row label="Reimbursement">
                {expense.method} · scheduled {formatDate(expense.scheduled_date)}
                {expense.paid_date && ` · paid ${formatDate(expense.paid_date)}${expense.payment_reference ? ` (${expense.payment_reference})` : ""}`}
              </Row>
            )}
          </dl>

          <ActionPanel expense={expense} identity={identity} segregation={segregation} onDone={() => setVersion((v) => v + 1)} />

          <h3 className="mt-5 mb-2 text-sm font-semibold">Approval</h3>
          {expense.levels.length === 0 ? (
            <p className="text-sm text-slate-500">
              {expense.status === "draft" ? "Not submitted yet." : "No approval needed (auto-approved)."}
            </p>
          ) : (
            <ol className="space-y-1 text-sm">
              {expense.levels.map((role, i) => {
                const done = expense.approvals[i];
                return (
                  <li key={role + i} className="flex gap-2">
                    <span>{done ? "✓" : "○"}</span>
                    <span className="capitalize">{role}</span>
                    {done && (
                      <span className="text-slate-500">
                        {done.approver}, {formatDate(done.ts)}
                        {done.comment ? ` — “${done.comment}”` : ""}
                      </span>
                    )}
                  </li>
                );
              })}
            </ol>
          )}

          {expense.duplicates && expense.duplicates.length > 0 && (
            <>
              <h3 className="mt-5 mb-2 text-sm font-semibold">Possible duplicates</h3>
              <ul className="space-y-1 text-sm">
                {expense.duplicates.map((d) => (
                  <li key={d.expense_id}>
                    <a className="text-blue-700 hover:underline" href={`#/expenses/${d.expense_id}`}>
                      {d.expense_id.slice(0, 8)}
                    </a>{" "}
                    <span className="text-slate-500">{d.reason}</span>
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      )}
    </section>
  );
}
