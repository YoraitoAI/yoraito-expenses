import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { formatDate } from "../format";
import type { Identity } from "../identity";
import { type Proposal, describeProposal, forUser, proposerLabel } from "../proposals";
import { btnDanger, btnPrimary, btnQuiet, card, input, notice } from "../ui/styles";

function ProposalCard({ p, identity, onDone }: { p: Proposal; identity: Identity; onDone: () => void }) {
  const d = describeProposal(p);
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const decide = async (kind: "approve" | "reject") => {
    setBusy(true);
    setError("");
    try {
      await api(`/api/proposals/${encodeURIComponent(p.proposal_id)}/${kind}`, identity, { method: "POST", body: JSON.stringify(kind === "reject" ? { comment: reason } : {}) });
      onDone();
    } catch (e) {
      setError((e as Error).message); // e.g. "unknown category 'typo'": the proposal stays pending
      setBusy(false);
    }
  };

  return (
    <article className={`${card} p-5`}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-base font-semibold">{d.headline}</h2>
        <span className="text-xs text-muted">suggested by {proposerLabel(p.proposed_by)} · {formatDate(p.created_at)}</span>
      </div>
      <dl className="mt-3 grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
        {d.rows.map(([label, value]) => (
          <div key={label} className="flex gap-3">
            <dt className="w-24 shrink-0 text-muted">{label}</dt>
            <dd className="min-w-0 break-words tabular-nums">{value || "—"}</dd>
          </div>
        ))}
        {d.expenseId && (
          <div className="flex gap-3">
            <dt className="w-24 shrink-0 text-muted">Expense</dt>
            <dd>
              <a className="font-mono text-action hover:underline" href={`#/expenses/${d.expenseId}`}>
                {d.expenseId.slice(0, 8)}
              </a>
            </dd>
          </div>
        )}
      </dl>
      {p.summary && (
        <p className="mt-3 rounded-lg bg-faint p-2.5 text-sm text-muted">
          <span className="font-medium text-ink">Its note: </span>
          {p.summary}
        </p>
      )}
      {p.status === "pending" ? (
        <>
          <p className="mt-3 text-xs text-muted">{d.effect}</p>
          {error && <p className={`mt-3 ${notice.error}`}>{error}</p>}
          {rejecting ? (
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <input className={`${input} flex-1 basis-56`} placeholder="Why not? (optional)" value={reason} onChange={(e) => setReason(e.target.value)} aria-label="reason for rejecting" />
              <button disabled={busy} className={btnDanger} onClick={() => decide("reject")}>Reject</button>
              <button disabled={busy} className={btnQuiet} onClick={() => setRejecting(false)}>Cancel</button>
            </div>
          ) : (
            <div className="mt-3 flex flex-wrap gap-2">
              <button disabled={busy} className={btnPrimary} onClick={() => decide("approve")}>Approve</button>
              <button disabled={busy} className={btnQuiet} onClick={() => setRejecting(true)}>Reject…</button>
            </div>
          )}
        </>
      ) : (
        <p className="mt-3 text-sm text-muted">
          {p.status === "approved" ? "Approved" : "Rejected"} by {p.decided_by} on {formatDate(p.decided_at)}
          {p.comment ? ` — “${p.comment}”` : ""}
          {p.result?.expense_id && (
            <>
              {" · "}
              <a className="text-action hover:underline" href={`#/expenses/${p.result.expense_id}`}>
                open the expense
              </a>
            </>
          )}
        </p>
      )}
    </article>
  );
}

export function ProposalsPage({ identity, onDecided }: { identity: Identity; onDecided?: () => void }) {
  const [all, setAll] = useState<Proposal[] | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    api<Proposal[]>("/api/proposals", identity).then(setAll).catch((e: Error) => setError(e.message));
  }, [identity.user]);
  useEffect(load, [load]);
  const done = () => {
    load();
    onDecided?.(); // so the count beside "Proposals" in the nav is right straight away
  };

  const mine = all ? forUser(all, identity) : null;
  const pending = mine?.filter((p) => p.status === "pending") ?? [];
  const decided = mine?.filter((p) => p.status !== "pending") ?? [];

  return (
    <section>
      <h1 className="text-2xl font-semibold tracking-tight">Proposals</h1>
      <p className="mb-5 mt-1 max-w-2xl text-sm text-muted">
        Changes an AI client suggested for you. Nothing happens until you approve it, and approving only creates or edits a draft in your name: it never submits, approves or pays anything.
      </p>
      {!identity.user.trim() && <p className={`mb-4 ${notice.warn}`}>Set who you are acting as (top right) to see your proposals.</p>}
      {error && <p className={`mb-4 ${notice.error}`}>{error}</p>}
      {mine === null && !error && <p className="text-sm text-muted">Loading…</p>}
      {mine && pending.length === 0 && <p className={`${card} p-6 text-sm text-muted`}>Nothing is waiting for you.</p>}
      <div className="space-y-4">{pending.map((p) => <ProposalCard key={p.proposal_id} p={p} identity={identity} onDone={done} />)}</div>
      {decided.length > 0 && (
        <>
          <h2 className="mb-3 mt-8 text-sm font-semibold">Decided</h2>
          <div className="space-y-3">{decided.map((p) => <ProposalCard key={p.proposal_id} p={p} identity={identity} onDone={load} />)}</div>
        </>
      )}
    </section>
  );
}
