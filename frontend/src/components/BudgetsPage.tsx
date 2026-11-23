import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { formatMoney } from "../format";
import type { Identity } from "../identity";
import { type BudgetForm, type BudgetPosition, barPercent, budgetPayload, scopeLabel, validateBudget } from "../insights";

const STATE_STYLE = { ok: "bg-emerald-500", warn: "bg-amber-500", over: "bg-red-600" } as const;
const STATE_TEXT = { ok: "On track", warn: "Over 80%: a flag is added to new expenses", over: "At or over 100%: new expenses need finance approval" } as const;
const EMPTY: BudgetForm = { period: "", amount: "", category_id: "", project_id: "", department: "" };
const input = "w-full rounded border border-slate-300 px-2 py-1.5 text-sm";

export function BudgetsPage({ identity, currency }: { identity: Identity; currency: string }) {
  const [budgets, setBudgets] = useState<BudgetPosition[] | null>(null);
  const [error, setError] = useState("");
  const [form, setForm] = useState<BudgetForm>(EMPTY);
  const [shown, setShown] = useState(false);
  const [busy, setBusy] = useState(false);
  const canEdit = identity.roles.includes("finance") || identity.roles.includes("admin");
  const errors = validateBudget(form);

  const load = useCallback(() => {
    api<BudgetPosition[]>("/api/budgets", identity).then(setBudgets).catch((e: Error) => setError(e.message));
  }, [identity.user]);
  useEffect(load, [load]);

  const send = async (path: string, init: RequestInit) => {
    setBusy(true);
    setError("");
    try {
      await api(path, identity, init);
      load();
      return true;
    } catch (e) {
      setError((e as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  };
  const add = async () => {
    setShown(true);
    if (Object.keys(errors).length > 0) return;
    if (await send("/api/budgets", { method: "POST", body: JSON.stringify(budgetPayload(form)) })) {
      setForm(EMPTY);
      setShown(false);
    }
  };
  const set = (key: keyof BudgetForm, value: string) => setForm((f) => ({ ...f, [key]: value }));

  return (
    <section>
      <h2 className="mb-1 text-lg font-semibold">Budgets</h2>
      <p className="mb-4 text-sm text-slate-500">
        Committed means approved, scheduled or paid. Submitted expenses are shown as pending and are not counted until approved. Amounts are in {currency}.
      </p>
      {error && <p className="mb-4 rounded bg-red-50 p-3 text-sm text-red-800">{error}</p>}
      {budgets === null && !error && <p className="text-sm text-slate-500">Loading…</p>}
      {budgets && budgets.length === 0 && <p className="mb-4 rounded bg-white p-4 text-sm text-slate-500 shadow-sm">No budgets are set yet.</p>}
      <div className="space-y-3">
        {budgets?.map((b) => (
          <div key={b.budget_id} className="rounded-lg bg-white p-4 shadow-sm">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <div>
                <span className="font-medium">{b.period}</span> <span className="text-sm text-slate-500">· {scopeLabel(b)}</span>
              </div>
              <div className="text-sm tabular-nums">
                {formatMoney(b.committed, currency)} of {formatMoney(b.amount, currency)} <span className="font-medium">({b.pct}%)</span>
              </div>
            </div>
            <div className="mt-2 h-2.5 overflow-hidden rounded-full bg-slate-100" role="progressbar" aria-valuenow={barPercent(b.pct)} aria-valuemin={0} aria-valuemax={100} aria-label={`${b.period} budget used`}>
              <div className={`h-full ${STATE_STYLE[b.state]}`} style={{ width: `${barPercent(b.pct)}%` }} />
            </div>
            <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-500">
              <span>
                {STATE_TEXT[b.state]} · {formatMoney(b.remaining, currency)} remaining · {formatMoney(b.pending, currency)} pending approval
              </span>
              {canEdit && (
                <button disabled={busy} className="text-red-700 hover:underline" onClick={() => send(`/api/budgets/${encodeURIComponent(b.budget_id)}`, { method: "DELETE" })}>
                  Remove
                </button>
              )}
            </div>
          </div>
        ))}
      </div>

      {canEdit ? (
        <form className="mt-6 rounded-lg bg-white p-4 shadow-sm" onSubmit={(e) => { e.preventDefault(); add(); }}>
          <h3 className="mb-3 text-sm font-semibold">Add a budget</h3>
          <div className="grid gap-3 md:grid-cols-5">
            <label className="text-xs text-slate-600">Period<input className={input} placeholder="2026-Q4" value={form.period} onChange={(e) => set("period", e.target.value)} />
              {shown && errors.period && <span className="text-red-700">{errors.period}</span>}
            </label>
            <label className="text-xs text-slate-600">Amount ({currency})<input className={`${input} tabular-nums`} inputMode="decimal" value={form.amount} onChange={(e) => set("amount", e.target.value)} />
              {shown && errors.amount && <span className="text-red-700">{errors.amount}</span>}
            </label>
            <label className="text-xs text-slate-600">Category<input className={input} placeholder="any" value={form.category_id} onChange={(e) => set("category_id", e.target.value)} /></label>
            <label className="text-xs text-slate-600">Department<input className={input} placeholder="any" value={form.department} onChange={(e) => set("department", e.target.value)} /></label>
            <label className="text-xs text-slate-600">Project<input className={input} placeholder="any" value={form.project_id} onChange={(e) => set("project_id", e.target.value)} /></label>
          </div>
          <button disabled={busy} className="mt-3 rounded bg-blue-700 px-3 py-1.5 text-sm text-white disabled:opacity-50">Add budget</button>
        </form>
      ) : (
        <p className="mt-6 text-sm text-slate-500">Only finance can set or remove budgets. Add the finance role at the top to do so.</p>
      )}
    </section>
  );
}
