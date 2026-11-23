import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { formatMoney } from "../format";
import type { Identity } from "../identity";
import { type BudgetForm, type BudgetPosition, budgetPayload, scopeLabel, validateBudget } from "../insights";
import { Meter } from "../ui/Meter";
import { btnLinkDanger } from "../ui/styles";

const stateText = (state: "ok" | "warn" | "over", warnAt: number, blockAt: number) =>
  ({ ok: "On track", warn: `Over ${warnAt}%: a flag is added to new expenses`, over: `At or over ${blockAt}%: new expenses need finance approval` })[state];
const EMPTY: BudgetForm = { period: "", amount: "", category_id: "", project_id: "", department: "" };
const input = "w-full min-h-[38px] rounded-lg border border-rule bg-surface px-2.5 py-1.5 text-sm text-ink";

export function BudgetsPage({ identity, currency, warnAt = 80, blockAt = 100 }: { identity: Identity; currency: string; warnAt?: number; blockAt?: number }) {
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
      <p className="mb-4 text-sm text-muted">
        Committed means approved, scheduled or paid. Submitted expenses are shown as pending and are not counted until approved. Amounts are in {currency}.
      </p>
      {error && <p className="mb-4 rounded bg-bad-soft p-3 text-sm text-bad">{error}</p>}
      {budgets === null && !error && <p className="text-sm text-muted">Loading…</p>}
      {budgets && budgets.length === 0 && <p className="mb-4 rounded bg-surface p-4 text-sm text-muted">No budgets are set yet.</p>}
      <div className="space-y-3">
        {budgets?.map((b) => (
          <div key={b.budget_id} className="rounded-card border border-rule bg-surface p-4">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <div>
                <span className="font-medium">{b.period}</span> <span className="text-sm text-muted">· {scopeLabel(b)}</span>
              </div>
              <div className="text-sm tabular-nums">
                {formatMoney(b.committed, currency)} of {formatMoney(b.amount, currency)} <span className="font-medium">({b.pct}%)</span>
              </div>
            </div>
            <div className="mt-3">
              <Meter pct={b.pct} state={b.state} warnAt={warnAt} blockAt={blockAt} label={`${b.period} budget used`} />
              <div className="mt-1 flex justify-between font-mono text-[0.68rem] text-muted" aria-hidden="true">
                <span>0</span>
                <span style={{ marginLeft: "auto", marginRight: `${Math.max(0, 100 - warnAt - 6)}%` }}>{warnAt}% flag</span>
                <span>{blockAt}% finance</span>
              </div>
            </div>
            <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
              <span>
                {stateText(b.state, warnAt, blockAt)} · {formatMoney(b.remaining, currency)} remaining · {formatMoney(b.pending, currency)} pending approval
              </span>
              {canEdit && (
                <button disabled={busy} className={btnLinkDanger} onClick={() => send(`/api/budgets/${encodeURIComponent(b.budget_id)}`, { method: "DELETE" })}>
                  Remove
                </button>
              )}
            </div>
          </div>
        ))}
      </div>

      {canEdit ? (
        <form className="mt-6 rounded-card border border-rule bg-surface p-4" onSubmit={(e) => { e.preventDefault(); add(); }}>
          <h3 className="mb-3 text-sm font-semibold">Add a budget</h3>
          <div className="grid gap-3 md:grid-cols-5">
            <label className="text-xs text-muted">Period<input className={input} placeholder="2026-Q4" value={form.period} onChange={(e) => set("period", e.target.value)} />
              {shown && errors.period && <span className="text-bad">{errors.period}</span>}
            </label>
            <label className="text-xs text-muted">Amount ({currency})<input className={`${input} tabular-nums`} inputMode="decimal" value={form.amount} onChange={(e) => set("amount", e.target.value)} />
              {shown && errors.amount && <span className="text-bad">{errors.amount}</span>}
            </label>
            <label className="text-xs text-muted">Category<input className={input} placeholder="any" value={form.category_id} onChange={(e) => set("category_id", e.target.value)} /></label>
            <label className="text-xs text-muted">Department<input className={input} placeholder="any" value={form.department} onChange={(e) => set("department", e.target.value)} /></label>
            <label className="text-xs text-muted">Project<input className={input} placeholder="any" value={form.project_id} onChange={(e) => set("project_id", e.target.value)} /></label>
          </div>
          <button disabled={busy} className="mt-3 rounded bg-action px-3.5 py-2 text-sm text-action-ink disabled:opacity-50">Add budget</button>
        </form>
      ) : (
        <p className="mt-6 text-sm text-muted">Only finance can set or remove budgets. Add the finance role at the top to do so.</p>
      )}
    </section>
  );
}
