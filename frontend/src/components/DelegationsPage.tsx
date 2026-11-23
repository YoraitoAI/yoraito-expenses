import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { type Delegation, type DelegationForm, canRevoke, rolesToDelegate, validateDelegation } from "../delegations";
import { formatDate, roleLabel } from "../format";
import type { Identity } from "../identity";
import { btn, btnPrimary, card, input, label, notice } from "../ui/styles";

const today = () => new Date().toISOString().slice(0, 10);
const TONE: Record<Delegation["status"], string> = {
  active: "bg-ok-soft text-ok",
  upcoming: "bg-action-soft text-action",
  expired: "bg-faint text-muted",
  revoked: "bg-faint text-muted",
};

export function DelegationsPage({ identity, onChanged }: { identity: Identity; onChanged: () => void }) {
  const mine = rolesToDelegate(identity);
  const [list, setList] = useState<Delegation[] | null>(null);
  const [form, setForm] = useState<DelegationForm>({ delegate: "", role: mine[0] ?? "", start: today(), end: today() });
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    api<Delegation[]>("/api/delegations", identity).then(setList).catch((e: Error) => setError(e.message));
  }, [identity.user]);
  useEffect(load, [load]);

  const set = <K extends keyof DelegationForm>(key: K, value: string) => setForm((f) => ({ ...f, [key]: value }));
  const problems = validateDelegation(form, identity.user, today());
  const field = (key: keyof DelegationForm) => (tried && problems[key] ? <span className="mt-1 block text-xs text-bad">{problems[key]}</span> : null);

  const run = async (path: string, body?: object) => {
    setBusy(true);
    setError("");
    try {
      await api<Delegation>(path, identity, { method: "POST", body: body ? JSON.stringify(body) : undefined });
      load();
      onChanged(); // the nav and the queue depend on who is covering for whom
      return true;
    } catch (e) {
      setError((e as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  };
  const give = async () => {
    setTried(true);
    if (Object.keys(problems).length > 0) return;
    if (await run("/api/delegations", { ...form, delegate: form.delegate.trim() })) {
      setTried(false);
      setForm((f) => ({ ...f, delegate: "" }));
    }
  };

  return (
    <section>
      <h1 className="mb-1 text-2xl font-semibold tracking-tight">Delegation</h1>
      <p className="mb-5 text-sm text-muted">
        Going away? Hand one of your approving roles to someone for a few days. They approve in your place, the record shows both of you, and they still cannot approve their own expenses, yours, or anything you already approved.
      </p>
      {!identity.user.trim() && <p className={`mb-4 ${notice.warn}`}>Set who you are acting as (top right) first.</p>}
      {error && <p className={`mb-4 ${notice.error}`}>{error}</p>}

      {mine.length > 0 ? (
        <div className={`${card} mb-6 grid gap-4 p-5 sm:grid-cols-2`}>
          <label className={label}>
            Who covers for you
            <input className={`${input} mt-1`} value={form.delegate} onChange={(e) => set("delegate", e.target.value)} />
            {field("delegate")}
          </label>
          <label className={label}>
            Role to hand over
            <select className={`${input} mt-1`} value={form.role} onChange={(e) => set("role", e.target.value)}>
              {mine.map((r) => (
                <option key={r} value={r}>
                  {roleLabel(r)}
                </option>
              ))}
            </select>
            {field("role")}
          </label>
          <label className={label}>
            From
            <input type="date" className={`${input} mt-1`} value={form.start} onChange={(e) => set("start", e.target.value)} />
            {field("start")}
          </label>
          <label className={label}>
            Until (inclusive)
            <input type="date" className={`${input} mt-1`} value={form.end} onChange={(e) => set("end", e.target.value)} />
            {field("end")}
          </label>
          <div className="sm:col-span-2">
            <button className={btnPrimary} disabled={busy || !identity.user.trim()} onClick={give}>
              Delegate
            </button>
          </div>
        </div>
      ) : (
        <p className={`mb-6 ${notice.info}`}>You hold no approving role (manager, finance or CFO), so there is nothing for you to delegate.</p>
      )}

      {!list && !error && <p className="text-sm text-muted">Loading…</p>}
      {list && list.length === 0 && <p className={`${card} p-4 text-sm text-muted`}>Nobody has delegated anything yet.</p>}
      {list && list.length > 0 && (
        <ul className="grid gap-3">
          {list.map((d) => (
            <li key={d.delegation_id} className={`${card} flex flex-wrap items-center gap-x-3 gap-y-2 p-4 text-sm`}>
              <span className="min-w-0 flex-1">
                <strong>{d.delegator}</strong> hands the {roleLabel(d.role)} role to <strong>{d.delegate}</strong>
                <span className="block text-muted">
                  {formatDate(d.start)} to {formatDate(d.end)}
                  {d.revoked_by ? ` · revoked by ${d.revoked_by}` : ""}
                </span>
              </span>
              <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${TONE[d.status]}`}>{d.status}</span>
              {canRevoke(d, identity) && (
                <button className={btn} disabled={busy} onClick={() => run(`/api/delegations/${d.delegation_id}/revoke`)}>
                  Revoke
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
