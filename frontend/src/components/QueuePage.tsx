import { useCallback, useEffect, useState } from "react";
import { PAYMENT_METHODS, queuesFor } from "../actions";
import { api } from "../api";
import { formatDate, formatMoney } from "../format";
import type { Identity } from "../identity";
import type { Expense } from "../types";

const today = () => new Date().toISOString().slice(0, 10);

function Row({ e, extra }: { e: Expense; extra?: React.ReactNode }) {
  const next = e.status === "submitted" ? e.levels[e.approvals.length] : null;
  return (
    <li className="flex items-center gap-3 border-t border-slate-100 py-2 text-sm first:border-t-0">
      {extra}
      <a className="min-w-0 flex-1 text-blue-700 hover:underline" href={`#/expenses/${e.id}`}>
        {e.vendor || "(no vendor)"} <span className="text-slate-500">· {e.owner} · {formatDate(e.date)}</span>
      </a>
      {e.flags.length > 0 && <span className="text-xs text-amber-700">{e.flags.length} flag{e.flags.length > 1 ? "s" : ""}</span>}
      {next && <span className="text-xs text-slate-500">needs {next}</span>}
      <span className="tabular-nums">{formatMoney(e.base_amount, e.base_currency)}</span>
    </li>
  );
}

function Section({ title, empty, children }: { title: string; empty: string; children: React.ReactNode[] | null }) {
  return (
    <section className="mb-6 rounded-lg bg-white p-4 shadow-sm">
      <h3 className="mb-2 text-sm font-semibold">
        {title} <span className="font-normal text-slate-500">({children?.length ?? 0})</span>
      </h3>
      {children && children.length > 0 ? <ul>{children}</ul> : <p className="text-sm text-slate-500">{empty}</p>}
    </section>
  );
}

export function QueuePage({ identity, segregation }: { identity: Identity; segregation: boolean }) {
  const [expenses, setExpenses] = useState<Expense[] | null>(null);
  const [error, setError] = useState("");
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [method, setMethod] = useState<string>(PAYMENT_METHODS[0]);
  const [date, setDate] = useState(today());
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState("");

  const load = useCallback(() => {
    api<Expense[]>("/api/expenses", identity).then(setExpenses).catch((e: Error) => setError(e.message));
  }, [identity.user]);
  useEffect(load, [load]);

  const q = expenses ? queuesFor(expenses, identity, segregation) : null;
  const chosen = q ? q.toSchedule.filter((e) => picked.has(e.id)) : [];

  const schedule = async () => {
    setBusy(true);
    setError("");
    try {
      const batch = await api<{ total: string; currency: string }>("/api/batches", identity, {
        method: "POST",
        body: JSON.stringify({ expense_ids: chosen.map((e) => e.id), method, scheduled_date: date }),
      });
      setDone(`Scheduled ${chosen.length} expense${chosen.length > 1 ? "s" : ""}, ${formatMoney(batch.total, batch.currency)} by ${method} on ${date}.`);
      setPicked(new Set());
      load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const toggle = (id: string) => setPicked((s) => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n; });

  return (
    <section>
      <h2 className="mb-4 text-lg font-semibold">Waiting for you</h2>
      {!identity.user.trim() && <p className="mb-4 rounded bg-amber-50 p-3 text-sm text-amber-900">Enter your user id and roles at the top to see what is waiting for you.</p>}
      {error && <p className="mb-4 rounded bg-red-50 p-3 text-sm text-red-800">{error}</p>}
      {done && <p className="mb-4 rounded bg-emerald-50 p-3 text-sm text-emerald-900">{done}</p>}
      {!q && !error && <p className="text-sm text-slate-500">Loading…</p>}
      {q && (
        <>
          <Section title="To approve" empty="Nothing is waiting for your approval.">
            {q.toApprove.map((e) => <Row key={e.id} e={e} />)}
          </Section>
          <Section title="Approved, ready to schedule" empty="No approved expenses are waiting to be scheduled.">
            {q.toSchedule.map((e) => <Row key={e.id} e={e} extra={<input type="checkbox" aria-label={`select ${e.vendor}`} checked={picked.has(e.id)} onChange={() => toggle(e.id)} />} />)}
          </Section>
          {q.toSchedule.length > 0 && (
            <div className="-mt-3 mb-6 flex flex-wrap items-end gap-3 rounded-lg bg-slate-100 p-3 text-sm">
              <label className="text-xs text-slate-600">Method<br />
                <select className="rounded border border-slate-300 px-2 py-1.5 text-sm" value={method} onChange={(e) => setMethod(e.target.value)}>{PAYMENT_METHODS.map((m) => <option key={m}>{m}</option>)}</select>
              </label>
              <label className="text-xs text-slate-600">Pay on<br /><input className="rounded border border-slate-300 px-2 py-1.5 text-sm" value={date} onChange={(e) => setDate(e.target.value)} /></label>
              <button disabled={busy || chosen.length === 0} onClick={schedule} className="rounded bg-blue-700 px-3 py-1.5 text-sm text-white disabled:opacity-50">
                Schedule {chosen.length || ""} selected as one batch
              </button>
            </div>
          )}
          <Section title="Scheduled, ready to pay" empty="Nothing is scheduled and waiting for payment.">
            {q.toPay.map((e) => <Row key={e.id} e={e} extra={<span className="rounded bg-sky-100 px-2 py-0.5 text-xs text-sky-800">{e.method} · {formatDate(e.scheduled_date)}</span>} />)}
          </Section>
        </>
      )}
    </section>
  );
}
