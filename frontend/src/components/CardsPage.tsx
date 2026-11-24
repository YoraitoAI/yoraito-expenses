import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { type CardLine, type CardView, type Filter, type ImportResult, STATE_TEXT, importSummary, matchable, visibleLines } from "../cards";
import { formatDate, formatMoney } from "../format";
import type { Identity } from "../identity";
import type { Expense } from "../types";
import { btn, btnLink, btnPrimary, card, input, inputAuto, label, notice } from "../ui/styles";

const tone = { matched: "bg-ok-soft text-ok", suggested: "bg-warn-soft text-warn", unmatched: "bg-warn-soft text-warn", dismissed: "bg-faint text-muted", credit: "bg-faint text-muted" };

function ImportForm({ identity, onDone }: { identity: Identity; onDone: (r: ImportResult) => void }) {
  const [holder, setHolder] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [order, setOrder] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!file) return;
    setBusy(true);
    setError("");
    try {
      const body = new FormData();
      body.append("file", file);
      body.append("cardholder", holder.trim());
      body.append("date_order", order);
      onDone(await api<ImportResult>("/api/cards/import", identity, { method: "POST", body }));
      setFile(null);
      (document.getElementById("statement-file") as HTMLInputElement | null)?.form?.reset();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} aria-label="Import a statement" className={`${card} mb-6 grid gap-3 p-4 text-sm`}>
      <h2 className="font-semibold">Import a card statement</h2>
      <div className="grid gap-3 md:grid-cols-3">
        <label className="grid gap-1">
          <span className={label}>Whose card (their user name)</span>
          <input className={input} value={holder} onChange={(e) => setHolder(e.target.value)} placeholder="e.g. alice" required />
        </label>
        <label className="grid gap-1">
          <span className={label}>Statement file (CSV or OFX)</span>
          <input id="statement-file" className={input} type="file" accept=".csv,.ofx,.qfx,text/csv" onChange={(e) => setFile(e.target.files?.[0] ?? null)} required />
        </label>
        <label className="grid gap-1">
          <span className={label}>Dates in the file</span>
          <select className={inputAuto} value={order} onChange={(e) => setOrder(e.target.value)}>
            <option value="">Work it out (ask if unclear)</option>
            <option value="day">Day first (31/12/2026)</option>
            <option value="month">Month first (12/31/2026)</option>
          </select>
        </label>
      </div>
      {error && <p className={notice.error}>{error}</p>}
      <div>
        <button type="submit" className={btnPrimary} disabled={busy || !file || !holder.trim()}>
          {busy ? "Reading…" : "Import"}
        </button>
      </div>
    </form>
  );
}

function Row({ line, expenses, lines, showHolder, identity, onView, onError }: { line: CardLine; expenses: Expense[]; lines: CardLine[]; showHolder: boolean; identity: Identity; onView: (v: CardView) => void; onError: (m: string) => void }) {
  const [pick, setPick] = useState("");
  const [asking, setAsking] = useState(false);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const base = `/api/cards/lines/${line.line_id}`;

  const act = async (path: string, body?: object) => {
    setBusy(true);
    onError("");
    try {
      onView(await api<CardView>(base + path, identity, { method: "POST", body: body ? JSON.stringify(body) : undefined }));
      setAsking(false);
      setNote("");
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  // Upload the file, then put it on the (draft) expense; then read the list again so the prompt clears.
  const attach = async (expenseId: string, file?: File) => {
    if (!file) return;
    setBusy(true);
    onError("");
    try {
      const body = new FormData();
      body.append("file", file);
      const up = await api<{ sha256: string }>("/api/receipts", identity, { method: "POST", body });
      await api(`/api/expenses/${expenseId}/receipt`, identity, { method: "POST", body: JSON.stringify({ sha256: up.sha256 }) });
      onView(await api<CardView>("/api/cards/lines", identity));
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const options = matchable(expenses, line, lines);
  const best = line.suggestions[0];

  return (
    <li className={`${card} grid gap-3 p-4 text-sm`}>
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <span className={`rounded-full px-2 py-0.5 text-xs ${tone[line.state]}`}>{STATE_TEXT[line.state]}</span>
          <strong className="break-words">{line.description || "(no description)"}</strong>
        </div>
        <strong>{formatMoney(line.amount, line.currency || "")}</strong>
      </div>
      <div className="text-muted">
        {formatDate(line.date)}
        {showHolder ? ` · ${line.cardholder}` : ""}
        {line.card_label ? ` · ${line.card_label}` : ""}
      </div>

      {line.state === "matched" && line.match && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span>
            Expense: <a className="text-action underline" href={`#/expenses/${line.match.id}`}>{line.match.vendor || "no vendor"}</a> ({line.match.status})
          </span>
          {line.match.amount_differs && <span className="rounded-full bg-warn-soft px-2 py-0.5 text-xs text-warn">amount differs from the charge</span>}
          {line.missing_receipt ? (
            <>
              <span className="rounded-full bg-warn-soft px-2 py-0.5 text-xs text-warn">receipt missing</span>
              {line.match.status === "draft" ? (
                <label className={`${btnLink} cursor-pointer`}>
                  Attach receipt
                  <input type="file" accept="image/*,application/pdf" className="sr-only" disabled={busy} onChange={(e) => attach(line.match!.id, e.target.files?.[0])} />
                </label>
              ) : (
                <a className={btnLink} href={`#/expenses/${line.match.id}`}>Open the expense</a>
              )}
            </>
          ) : (
            <span className="rounded-full bg-ok-soft px-2 py-0.5 text-xs text-ok">receipt attached</span>
          )}
          <button type="button" className={btnLink} disabled={busy} onClick={() => act("/unmatch")}>Undo match</button>
        </div>
      )}

      {line.state === "suggested" && best && (
        <div className="flex flex-wrap items-center gap-3">
          <span>
            {best.strong ? "Probably " : "Possibly "}
            <a className="text-action underline" href={`#/expenses/${best.expense_id}`}>{best.vendor || "no vendor"}</a>, {formatDate(best.date)}
          </span>
          <button type="button" className={btnPrimary} disabled={busy} onClick={() => act("/match", { expense_id: best.expense_id })}>Match</button>
        </div>
      )}

      {(line.state === "suggested" || line.state === "unmatched") && (
        <div className="flex flex-wrap items-center gap-3">
          {options.length > 0 && (
            <>
              <select className={inputAuto} aria-label="Choose the expense for this charge" value={pick} onChange={(e) => setPick(e.target.value)}>
                <option value="">Match to another expense…</option>
                {options.map((e) => (
                  <option key={e.id} value={e.id}>{`${e.vendor || "no vendor"} · ${formatDate(e.date)} · ${formatMoney(e.amount, e.currency)}`}</option>
                ))}
              </select>
              <button type="button" className={btn} disabled={busy || !pick} onClick={() => act("/match", { expense_id: pick })}>Match</button>
            </>
          )}
          {line.state === "unmatched" && options.length === 0 && <span className="text-muted">Create an expense for this charge, then match it here.</span>}
          {!asking ? (
            <button type="button" className={btnLink} onClick={() => setAsking(true)}>No expense needed</button>
          ) : (
            <span className="flex flex-wrap items-center gap-2">
              <input className={`${inputAuto} w-56`} aria-label="Why no expense is needed" placeholder="Why? e.g. personal, repaying" value={note} onChange={(e) => setNote(e.target.value)} />
              <button type="button" className={btn} disabled={busy || !note.trim()} onClick={() => act("/dismiss", { note })}>Save</button>
              <button type="button" className={btnLink} onClick={() => setAsking(false)}>Cancel</button>
            </span>
          )}
        </div>
      )}

      {line.state === "dismissed" && line.dismissed && (
        <div className="flex flex-wrap items-center gap-3 text-muted">
          <span>{line.dismissed.by}: {line.dismissed.note}</span>
          <button type="button" className={btnLink} disabled={busy} onClick={() => act("/restore")}>Put back</button>
        </div>
      )}
    </li>
  );
}

export function CardsPage({ identity, isFinance }: { identity: Identity; isFinance: boolean }) {
  const [view, setView] = useState<CardView | null>(null);
  const [expenses, setExpenses] = useState<Expense[]>([]);
  const [filter, setFilter] = useState<Filter>("attention");
  const [error, setError] = useState("");
  const [imported, setImported] = useState("");

  const load = useCallback(() => {
    api<CardView>("/api/cards/lines", identity).then(setView).catch((e: Error) => setError(e.message));
    api<Expense[]>("/api/expenses", identity).then(setExpenses).catch(() => setExpenses([]));
  }, [identity.user]);
  useEffect(load, [load]);

  const lines = view?.lines ?? [];
  const shown = visibleLines(lines, filter);
  const c = view?.counts;

  return (
    <section>
      <h1 className="mb-1 text-2xl font-semibold tracking-tight">Card statements</h1>
      <p className="mb-5 text-sm text-muted">
        Charges on a company card, matched to your expenses so nothing is left without a receipt. A match is always your decision; the suggestions are only a starting point.
      </p>
      {isFinance && (
        <ImportForm
          identity={identity}
          onDone={(r) => {
            setImported(importSummary(r));
            load();
          }}
        />
      )}
      {imported && <p className={`mb-4 ${notice.ok}`}>{imported}</p>}
      {error && <p className={`mb-4 ${notice.error}`}>{error}</p>}
      {c && (
        <div className="mb-4 flex flex-wrap items-center gap-x-5 gap-y-2 text-sm">
          <span><strong>{c.missing_receipt}</strong> missing a receipt</span>
          <span><strong>{c.matched}</strong> matched</span>
          <span className="flex gap-1" role="group" aria-label="Show">
            <button type="button" className={filter === "attention" ? btnPrimary : btn} aria-pressed={filter === "attention"} onClick={() => setFilter("attention")}>Needs attention</button>
            <button type="button" className={filter === "all" ? btnPrimary : btn} aria-pressed={filter === "all"} onClick={() => setFilter("all")}>All charges</button>
          </span>
        </div>
      )}
      {view && lines.length === 0 && <p className={notice.info}>{isFinance ? "No statements imported yet. Import one above." : "No card charges for you yet."}</p>}
      {view && lines.length > 0 && shown.length === 0 && <p className={notice.ok}>Everything is matched and has a receipt.</p>}
      {shown.length > 0 && (
        <ul className="grid gap-3" aria-label="Card charges">
          {shown.map((l) => (
            <Row key={l.line_id} line={l} expenses={expenses} lines={lines} showHolder={isFinance} identity={identity} onView={setView} onError={setError} />
          ))}
        </ul>
      )}
    </section>
  );
}
