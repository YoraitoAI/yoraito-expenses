import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { formatMoney } from "../format";
import type { Identity } from "../identity";
import type { Expense } from "../types";
import { STATUS_TEXT, type Trip, awaitingDecision, budgetLine, dateRange, tripTone } from "../trips";
import { btn, btnLink, btnPrimary, card, input, label, notice } from "../ui/styles";

const tone = { ok: "bg-ok-soft text-ok", warn: "bg-warn-soft text-warn", bad: "bg-bad-soft text-bad", quiet: "bg-faint text-muted" };

function PlanForm({ identity, onDone }: { identity: Identity; onDone: () => void }) {
  const blank = { name: "", destination: "", start: "", end: "", budget: "", purpose: "" };
  const [f, setF] = useState(blank);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const set = (k: keyof typeof blank, v: string) => setF((x) => ({ ...x, [k]: v }));

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api("/api/trips", identity, { method: "POST", body: JSON.stringify({ ...f, budget: f.budget.trim() || null }) });
      setF(blank);
      onDone();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const field = (k: keyof typeof blank, text: string, props: React.InputHTMLAttributes<HTMLInputElement> = {}) => (
    <label className="grid gap-1">
      <span className={label}>{text}</span>
      <input className={input} value={f[k]} onChange={(e) => set(k, e.target.value)} {...props} />
    </label>
  );
  return (
    <form onSubmit={submit} aria-label="Plan a trip" className={`${card} mb-6 grid gap-3 p-4 text-sm`}>
      <h2 className="font-semibold">Plan a trip</h2>
      <p className="text-muted">Ask for approval before you spend. Once it is approved you can put expenses on it, and see what is spent against the budget.</p>
      <div className="grid gap-3 md:grid-cols-2">
        {field("name", "Name", { required: true, placeholder: "e.g. Berlin conference" })}
        {field("destination", "Where", { required: true })}
        {field("start", "First day", { type: "date", required: true })}
        {field("end", "Last day", { type: "date", required: true })}
        {field("budget", "Budget (optional)", { inputMode: "decimal", placeholder: "in the company currency" })}
        {field("purpose", "Why")}
      </div>
      {error && <p className={notice.error}>{error}</p>}
      <div>
        <button type="submit" className={btnPrimary} disabled={busy}>
          {busy ? "Sending…" : "Ask for approval"}
        </button>
      </div>
    </form>
  );
}

function TripCard({ trip, me, expenses, currency, identity, onChanged, onError }: { trip: Trip; me: string; expenses: Expense[]; currency: string; identity: Identity; onChanged: () => void; onError: (m: string) => void }) {
  const [rejecting, setRejecting] = useState(false);
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const act = async (action: string, body?: object) => {
    setBusy(true);
    onError("");
    try {
      await api(`/api/trips/${trip.trip_id}/${action}`, identity, { method: "POST", body: JSON.stringify(body ?? {}) });
      setRejecting(false);
      setComment("");
      onChanged();
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const mine = trip.owner === me;
  const linked = expenses.filter((e) => e.trip_id === trip.trip_id && e.status !== "void");
  const canDecide = trip.status === "requested" && !mine;

  return (
    <li className={`${card} grid gap-3 p-4 text-sm`}>
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <span className={`rounded-full px-2 py-0.5 text-xs ${tone[tripTone(trip.status)]}`}>{STATUS_TEXT[trip.status]}</span>
        <strong className="break-words">{trip.name}</strong>
        <span className="text-muted">{trip.destination}</span>
      </div>
      <div className="text-muted">
        {dateRange(trip.start, trip.end)}
        {!mine ? ` · ${trip.owner}` : ""}
        {trip.purpose ? ` · ${trip.purpose}` : ""}
      </div>
      {trip.status === "approved" && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
          <span className={trip.summary.over_budget ? "font-medium text-bad" : ""}>{budgetLine(trip.summary, currency)}</span>
          {mine && (trip.summary.draft_count ?? 0) > 0 && <span className="text-muted">plus {trip.summary.draft_count} draft{trip.summary.draft_count === 1 ? "" : "s"} not yet submitted</span>}
        </div>
      )}
      {trip.status === "rejected" && trip.decision_comment && <p className={notice.error}>{trip.decided_by}: {trip.decision_comment}</p>}
      {trip.status === "approved" && trip.decided_by && trip.decision_comment && <p className="text-muted">{trip.decided_by}: {trip.decision_comment}</p>}

      {linked.length > 0 && (
        <ul className="grid gap-1" aria-label="Expenses on this trip">
          {linked.map((e) => (
            <li key={e.id} className="flex flex-wrap items-center justify-between gap-x-2">
              <a className="inline-flex min-h-[36px] items-center text-action underline" href={`#/expenses/${e.id}`}>{e.vendor || "no vendor"}</a>
              <span className="text-muted">{e.status} · {formatMoney(e.base_amount, e.base_currency)}</span>
            </li>
          ))}
        </ul>
      )}

      <div className="flex flex-wrap items-center gap-3">
        {mine && trip.status === "approved" && <a className={btn} href="#/new">Add an expense</a>}
        {mine && (trip.status === "requested" || trip.status === "approved") && (
          <button type="button" className={btnLink} disabled={busy} onClick={() => act("cancel")}>Cancel trip</button>
        )}
        {canDecide && !rejecting && (
          <>
            <button type="button" className={btnPrimary} disabled={busy} onClick={() => act("approve")}>Approve</button>
            <button type="button" className={btn} disabled={busy} onClick={() => setRejecting(true)}>Decline…</button>
          </>
        )}
        {canDecide && rejecting && (
          <span className="flex flex-wrap items-center gap-2">
            <input className={`${input} w-64`} aria-label="Why you are declining" placeholder="Why?" value={comment} onChange={(e) => setComment(e.target.value)} />
            <button type="button" className={btn} disabled={busy || !comment.trim()} onClick={() => act("reject", { comment })}>Decline trip</button>
            <button type="button" className={btnLink} onClick={() => setRejecting(false)}>Back</button>
          </span>
        )}
      </div>
    </li>
  );
}

export function TripsPage({ identity, currency }: { identity: Identity; currency: string }) {
  const [trips, setTrips] = useState<Trip[] | null>(null);
  const [expenses, setExpenses] = useState<Expense[]>([]);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    api<Trip[]>("/api/trips", identity).then(setTrips).catch((e: Error) => setError(e.message));
    api<Expense[]>("/api/expenses", identity).then(setExpenses).catch(() => setExpenses([]));
  }, [identity.user]);
  useEffect(load, [load]);

  const me = identity.user;
  const waiting = trips ? awaitingDecision(trips, me) : [];
  const rest = trips ? trips.filter((t) => !waiting.includes(t)) : [];
  const card_ = (t: Trip) => <TripCard key={t.trip_id} trip={t} me={me} expenses={expenses} currency={currency} identity={identity} onChanged={load} onError={setError} />;

  return (
    <section>
      <h1 className="mb-1 text-2xl font-semibold tracking-tight">Trips</h1>
      <p className="mb-5 text-sm text-muted">Ask before you travel. An approved trip is where its expenses go, with a budget you can watch.</p>
      <PlanForm identity={identity} onDone={load} />
      {error && <p className={`mb-4 ${notice.error}`}>{error}</p>}
      {waiting.length > 0 && (
        <>
          <h2 className="mb-2 font-semibold">Waiting for your decision</h2>
          <ul className="mb-6 grid gap-3" aria-label="Trips waiting for you">{waiting.map(card_)}</ul>
        </>
      )}
      {trips && rest.length === 0 && waiting.length === 0 && <p className={notice.info}>No trips yet. Plan one above.</p>}
      {rest.length > 0 && (
        <>
          <h2 className="mb-2 font-semibold">Trips</h2>
          <ul className="grid gap-3" aria-label="Trips">{rest.map(card_)}</ul>
        </>
      )}
    </section>
  );
}
