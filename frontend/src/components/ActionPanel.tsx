import { useState } from "react";
import { type ActionKey, PAYMENT_METHODS, availableActions } from "../actions";
import { api } from "../api";
import type { Identity } from "../identity";
import type { Expense } from "../types";

const today = () => new Date().toISOString().slice(0, 10);
const input = "min-h-[38px] rounded-lg border border-rule bg-surface px-2.5 py-1.5 text-sm text-ink";

interface Props {
  expense: Expense;
  identity: Identity;
  segregation: boolean;
  onDone: () => void;
}

/** The actions this person may take on one expense. The daemon is the authority: if it refuses, its message is shown. */
export function ActionPanel({ expense, identity, segregation, onDone }: Props) {
  const actions = availableActions(expense, identity, segregation);
  const [comment, setComment] = useState("");
  const [method, setMethod] = useState<string>(PAYMENT_METHODS[0]);
  const [date, setDate] = useState(today());
  const [reference, setReference] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  if (actions.length === 0) return null;
  const has = (a: ActionKey) => actions.includes(a);

  const run = async (path: string, body?: object) => {
    setBusy(true);
    setError("");
    try {
      await api(path, identity, { method: "POST", ...(body ? { body: JSON.stringify(body) } : {}) });
      setComment("");
      onDone();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const base = `/api/expenses/${encodeURIComponent(expense.id)}`;
  const button = "rounded px-3.5 py-2 text-sm disabled:opacity-50";
  const plain = `${button} border border-rule bg-surface`;

  return (
    <div className="mt-5 rounded-lg border border-rule bg-faint p-4">
      <h3 className="mb-3 text-sm font-semibold">Your actions</h3>
      {error && <p className="mb-3 rounded bg-bad-soft p-2 text-sm text-bad">{error}</p>}

      {(has("submit") || has("recall") || has("resubmit") || has("void")) && (
        <div className="flex flex-wrap gap-2">
          {has("submit") && <button disabled={busy} className={`${button} bg-action text-action-ink`} onClick={() => run(`${base}/submit`)}>Submit for approval</button>}
          {has("recall") && <button disabled={busy} className={plain} onClick={() => run(`${base}/recall`)}>Recall to draft</button>}
          {has("resubmit") && <button disabled={busy} className={plain} onClick={() => run(`${base}/resubmit`)}>Reopen as draft to correct</button>}
          {has("void") && <button disabled={busy} className={`${button} border border-rule bg-surface text-bad`} onClick={() => run(`${base}/void`)}>Void</button>}
        </div>
      )}

      {has("approve") && (
        <div className="space-y-2">
          <textarea className={`${input} w-full`} rows={2} placeholder="Comment (required to reject)" value={comment} onChange={(e) => setComment(e.target.value)} aria-label="comment" />
          <div className="flex gap-2">
            <button disabled={busy} className={`${button} bg-ok text-surface`} onClick={() => run(`${base}/approve`, { comment })}>Approve</button>
            <button
              disabled={busy || !comment.trim()}
              title={comment.trim() ? "" : "Say why you are rejecting it"}
              className={`${button} border border-rule bg-surface text-bad`}
              onClick={() => run(`${base}/reject`, { comment })}
            >
              Reject
            </button>
          </div>
        </div>
      )}

      {has("schedule") && (
        <div className="flex flex-wrap items-end gap-2">
          <label className="text-xs text-muted">Method<br />
            <select className={input} value={method} onChange={(e) => setMethod(e.target.value)}>{PAYMENT_METHODS.map((m) => <option key={m}>{m}</option>)}</select>
          </label>
          <label className="text-xs text-muted">Pay on<br /><input className={input} value={date} onChange={(e) => setDate(e.target.value)} placeholder="YYYY-MM-DD" /></label>
          <button disabled={busy} className={`${button} bg-action text-action-ink`} onClick={() => run("/api/batches", { expense_ids: [expense.id], method, scheduled_date: date })}>Schedule reimbursement</button>
        </div>
      )}

      {has("pay") && (
        <div className="flex flex-wrap items-end gap-2">
          <label className="text-xs text-muted">Paid on<br /><input className={input} value={date} onChange={(e) => setDate(e.target.value)} placeholder="YYYY-MM-DD" /></label>
          <label className="text-xs text-muted">Payment reference<br /><input className={input} value={reference} onChange={(e) => setReference(e.target.value)} /></label>
          <button disabled={busy} className={`${button} bg-ok text-surface`} onClick={() => run(`${base}/pay`, { paid_date: date, reference })}>Record payment</button>
        </div>
      )}
    </div>
  );
}
