import { useEffect, useState } from "react";
import { api } from "../api";
import { formatDate, formatMoney, roleLabel } from "../format";
import type { Identity } from "../identity";
import type { Expense } from "../types";
import type { Trip } from "../trips";
import { Icon } from "../ui/Icon";
import { card, notice } from "../ui/styles";
import { ActionPanel } from "./ActionPanel";
import { StatusBadge } from "./StatusBadge";

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex gap-4 border-t border-faint py-2.5 text-sm">
      <dt className="w-32 shrink-0 text-muted">{label}</dt>
      <dd className="min-w-0 break-words">{children || <span className="text-muted">—</span>}</dd>
    </div>
  );
}

export function ExpenseDetail({ id, identity, segregation }: { id: string; identity: Identity; segregation: boolean }) {
  const [expense, setExpense] = useState<Expense | null>(null);
  const [version, setVersion] = useState(0); // bumped after an action, to reload the expense
  const [error, setError] = useState("");
  const [trip, setTrip] = useState<Trip | null>(null);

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

  // The trip's name, if the expense is on one the person may see.
  useEffect(() => {
    setTrip(null);
    if (!expense?.trip_id) return;
    api<Trip[]>("/api/trips", identity).then((all) => setTrip(all.find((t) => t.trip_id === expense.trip_id) ?? null)).catch(() => setTrip(null));
  }, [expense?.trip_id, identity.user]);

  return (
    <section>
      <a className="text-sm text-action hover:underline" href="#/">
        ← All expenses
      </a>
      {error && <p className={`mt-4 ${notice.error}`}>{error}</p>}
      {!error && !expense && <p className="mt-4 text-sm text-muted">Loading…</p>}
      {expense && (
        <div className={`${card} mt-3 p-6`}>
          <div className="flex items-start justify-between gap-4">
            <div className="min-w-0">
              <h1 className="text-2xl font-semibold tracking-tight">{expense.vendor || "(no vendor)"}</h1>
              <p className="mt-1 text-3xl font-semibold tabular-nums tracking-tight">{formatMoney(expense.amount, expense.currency)}</p>
              {expense.currency !== expense.base_currency && (
                <p className="mt-1 text-sm text-muted tabular-nums">
                  {formatMoney(expense.base_amount, expense.base_currency)} at {expense.fx_rate}
                </p>
              )}
            </div>
            <StatusBadge status={expense.status} />
          </div>

          {expense.flags.length > 0 && (
            <ul className="mt-5 space-y-1.5 rounded-lg bg-warn-soft p-3.5 text-sm text-warn">
              {expense.flags.map((f) => (
                <li key={f} className="flex items-start gap-2">
                  <Icon name="warn" className="mt-1 h-3 w-3" />
                  <span>{f}</span>
                </li>
              ))}
            </ul>
          )}
          {expense.status === "rejected" && expense.reject_reason && <p className={`mt-4 ${notice.error}`}>Rejected: {expense.reject_reason}</p>}

          <dl className="mt-5">
            <Row label="Date">
              <span className="tabular-nums">{formatDate(expense.date)}</span>
            </Row>
            <Row label="Owner">{expense.owner}</Row>
            <Row label="Category">{expense.category_id}</Row>
            <Row label="Department">{expense.department}</Row>
            <Row label="Project">{expense.project_id}</Row>
            {expense.trip_id && <Row label="Trip">{trip ? `${trip.name} (${trip.start} to ${trip.end})` : "on a trip"}</Row>}
            <Row label="Description">{expense.description}</Row>
            <Row label="Receipt">
              {expense.receipt_sha256 && (
                <a className="font-mono text-action hover:underline" href={`/api/receipts/${expense.receipt_sha256}/file`} target="_blank" rel="noreferrer">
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

          <h2 className="mb-2 mt-6 text-sm font-semibold">Approval</h2>
          {expense.levels.length === 0 ? (
            <p className="text-sm text-muted">{expense.status === "draft" ? "Not submitted yet." : "No approval needed (auto-approved)."}</p>
          ) : (
            <ol className="space-y-1.5 text-sm">
              {expense.levels.map((role, i) => {
                const done = expense.approvals[i];
                return (
                  <li key={role + i} className="flex items-center gap-2">
                    <span className={done ? "text-ok" : "text-muted"}>
                      <Icon name={done ? "check" : "ring"} />
                      <span className="sr-only">{done ? "approved" : "waiting"}</span>
                    </span>
                    <span>{roleLabel(role)}</span>
                    {done && (
                      <span className="text-muted">
                        {done.approver}{done.on_behalf_of ? ` for ${done.on_behalf_of}` : ""}, {formatDate(done.ts)}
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
              <h2 className="mb-2 mt-6 text-sm font-semibold">Possible duplicates</h2>
              <ul className="space-y-1 text-sm">
                {expense.duplicates.map((d) => (
                  <li key={d.expense_id}>
                    <a className="font-mono text-action hover:underline" href={`#/expenses/${d.expense_id}`}>
                      {d.expense_id.slice(0, 8)}
                    </a>{" "}
                    <span className="text-muted">{d.reason}</span>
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
