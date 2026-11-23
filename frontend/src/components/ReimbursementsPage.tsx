import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { BATCH_STATUS, type Batch, canPayBatch, owed } from "../batches";
import { formatDate, formatMoney } from "../format";
import type { Identity } from "../identity";
import { btnPrimary, card, input, label, notice } from "../ui/styles";

const today = () => new Date().toISOString().slice(0, 10);
const TONE: Record<Batch["status"], string> = { scheduled: "bg-action-soft text-action", partly_paid: "bg-warn-soft text-warn", paid: "bg-ok-soft text-ok" };

function BatchCard({ b, identity, segregation, onPaid }: { b: Batch; identity: Identity; segregation: boolean; onPaid: () => void }) {
  const [date, setDate] = useState(today());
  const [reference, setReference] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const pay = async () => {
    setBusy(true);
    setError("");
    try {
      await api<Batch>(`/api/batches/${b.batch_id}/pay`, identity, { method: "POST", body: JSON.stringify({ paid_date: date, reference }) });
      onPaid();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <li className={`${card} p-4`}>
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h3 className="text-base font-semibold tabular-nums">{formatMoney(b.total, b.currency)}</h3>
        <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${TONE[b.status]}`}>{BATCH_STATUS[b.status]}</span>
        <span className="text-sm text-muted">
          {b.method} · {formatDate(b.scheduled_date)} · {b.lines.length} expense{b.lines.length === 1 ? "" : "s"} · scheduled by {b.created_by}
        </span>
      </div>
      <h4 className="mb-1 mt-3 text-xs font-medium uppercase tracking-wide text-muted">Who is paid</h4>
      <ul className="text-sm">
        {b.payouts.map((p) => (
          <li key={p.owner} className="flex gap-3 border-t border-faint py-1.5 first:border-t-0">
            <span className="min-w-0 flex-1">
              {p.owner} <span className="text-muted">· {p.count} expense{p.count === 1 ? "" : "s"}</span>
            </span>
            <span className="tabular-nums">{formatMoney(p.total, b.currency)}</span>
          </li>
        ))}
      </ul>
      <details className="mt-2 text-sm">
        <summary className="inline-flex min-h-[36px] cursor-pointer items-center text-action">Expenses in this batch</summary>
        <ul>
          {b.lines.map((l) => (
            <li key={l.expense_id} className="flex gap-3 border-t border-faint py-1.5">
              <a className="min-w-0 flex-1 text-action hover:underline" href={`#/expenses/${l.expense_id}`}>
                {l.vendor || "(no vendor)"} <span className="text-muted">· {l.owner}</span>
              </a>
              <span className="text-xs text-muted">{l.status}</span>
              <span className="tabular-nums">{formatMoney(l.base_amount, b.currency)}</span>
            </li>
          ))}
        </ul>
      </details>
      {canPayBatch(b, identity, segregation) && (
        <div className="mt-3 flex flex-wrap items-end gap-3 rounded-lg bg-faint p-3">
          <label className={label}>
            Paid on
            <input type="date" className={`${input} mt-1`} value={date} onChange={(e) => setDate(e.target.value)} />
          </label>
          <label className={label}>
            Reference
            <input className={`${input} mt-1`} value={reference} placeholder="bank or ACH reference" onChange={(e) => setReference(e.target.value)} />
          </label>
          <button className={btnPrimary} disabled={busy || !date} onClick={pay}>
            Mark {owed(b)} as paid
          </button>
        </div>
      )}
      {error && <p className={`mt-3 ${notice.error}`}>{error}</p>}
    </li>
  );
}

export function ReimbursementsPage({ identity, segregation }: { identity: Identity; segregation: boolean }) {
  const [batches, setBatches] = useState<Batch[] | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    api<Batch[]>("/api/batches", identity).then(setBatches).catch((e: Error) => setError(e.message));
  }, [identity.user]);
  useEffect(load, [load]);

  return (
    <section>
      <h1 className="mb-1 text-2xl font-semibold tracking-tight">Reimbursements</h1>
      <p className="mb-5 text-sm text-muted">
        Each batch is what finance scheduled to pay together. Marking it paid records every expense in it as paid, with one reference, or none if any of them is not allowed.
      </p>
      {error && <p className={`mb-4 ${notice.error}`}>{error}</p>}
      {!batches && !error && <p className="text-sm text-muted">Loading…</p>}
      {batches && batches.length === 0 && <p className={`${card} p-4 text-sm text-muted`}>Nothing has been scheduled yet. Schedule approved expenses from “Waiting for me”.</p>}
      {batches && batches.length > 0 && (
        <ul className="grid gap-4">
          {batches.map((b) => (
            <BatchCard key={b.batch_id} b={b} identity={identity} segregation={segregation} onPaid={load} />
          ))}
        </ul>
      )}
    </section>
  );
}
