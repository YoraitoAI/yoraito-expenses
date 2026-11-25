import { useCallback, useEffect, useState } from "react";
import { type BooksCheck, type BooksLink, type JournalFormat, type JournalList, type JournalMeta, FORMAT_TEXT, SETUP_NOTE, checkText, downloadName, providerName, skippedText, syncedText, waitingText } from "../accounting";
import { api, download } from "../api";
import type { Identity } from "../identity";
import { btn, btnLink, btnPrimary, card, inputAuto, label, notice } from "../ui/styles";

export function AccountingPage({ identity, currency }: { identity: Identity; currency: string }) {
  const [data, setData] = useState<JournalList | null>(null);
  const [format, setFormat] = useState<JournalFormat>("csv");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [made, setMade] = useState<(JournalMeta & { skipped?: unknown[] }) | null>(null);
  const [books, setBooks] = useState<BooksLink | null>(null);
  const [checks, setChecks] = useState<Record<string, BooksCheck | string>>({});
  const [checking, setChecking] = useState("");

  useEffect(() => {
    api<BooksLink>("/api/accounting/link", identity).then(setBooks).catch(() => setBooks({ connected: false }));
  }, [identity.user]);
  // When the books are Xero (or QuickBooks), the file their importer takes is already chosen.
  useEffect(() => {
    if (books?.connected && books.provider in FORMAT_TEXT) setFormat(books.provider as JournalFormat);
  }, [books]);
  const readChart = async () => {
    setError("");
    try {
      setBooks(await api<BooksLink>("/api/accounting/link/sync", identity, { method: "POST" }));
    } catch (e) {
      setError((e as Error).message);
    }
  };
  const check = async (j: JournalMeta) => {
    setChecking(j.journal_id);
    try {
      setChecks((c) => ({ ...c, [j.journal_id]: undefined as unknown as string }));
      const result = await api<BooksCheck>(`/api/journals/${j.journal_id}/check`, identity, { method: "POST" });
      setChecks((c) => ({ ...c, [j.journal_id]: result }));
    } catch (e) {
      setChecks((c) => ({ ...c, [j.journal_id]: (e as Error).message }));
    } finally {
      setChecking("");
    }
  };

  const load = useCallback(() => {
    api<JournalList>("/api/journals", identity).then(setData).catch((e: Error) => setError(e.message));
  }, [identity.user]);
  useEffect(load, [load]);

  const create = async () => {
    setBusy(true);
    setError("");
    setMade(null);
    try {
      const j = await api<JournalMeta>("/api/journals", identity, { method: "POST", body: JSON.stringify({ format, start: start || null, end: end || null }) });
      setMade(j);
      load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const get = (j: JournalMeta) => download(`/api/journals/${j.journal_id}/download`, identity, downloadName(j)).catch((e: Error) => setError(e.message));

  return (
    <section>
      <h1 className="mb-1 text-2xl font-semibold tracking-tight">Accounting journals</h1>
      <p className="mb-5 text-sm text-muted">
        Turn approved expenses into journal entries your accountant imports. Each expense goes into exactly one journal, so nothing is booked twice.
      </p>
      {error && <p className={`mb-4 ${notice.error}`}>{error}</p>}
      {books && (
        <div className={`${card} mb-4 flex flex-wrap items-center justify-between gap-3 p-4 text-sm`} aria-label="Accounting system">
          {books.connected ? (
            <>
              <p>
                <strong>Connected to {providerName(books.provider)}</strong>
                {books.organisation ? ` · ${books.organisation}` : ""} · {books.accounts} accounts · {syncedText(books.synced_at)}
                <span className="block text-muted">Read only: Expenses reads your chart and checks what was booked. It never posts to {providerName(books.provider)}.</span>
              </p>
              <button type="button" className={btn} onClick={() => void readChart()}>Read the chart again</button>
            </>
          ) : (
            <p className="text-muted">No accounting system is connected, so GL codes are typed and imports are not checked. See the README, "Connect your accounting system".</p>
          )}
        </div>
      )}
      {data && !data.payable_account && <p className={`mb-4 ${notice.warn}`}>{SETUP_NOTE}</p>}
      {data && (
        <div className={`${card} mb-6 grid gap-3 p-4 text-sm`}>
          <p>{waitingText(data.waiting, currency)}</p>
          {data.skipped.length > 0 && (
            <div className={notice.warn}>
              <p>{skippedText(data.skipped.length)}</p>
              <ul className="mt-1 list-disc pl-5">
                {data.skipped.slice(0, 5).map((s) => (
                  <li key={s.id}>{s.vendor || "no vendor"} ({s.owner}, {s.date})</li>
                ))}
              </ul>
              <a className={`${btnLink} mt-1`} href="#/categories">Set GL accounts on categories</a>
            </div>
          )}
          <div className="grid gap-3 md:grid-cols-3">
            <label className="grid gap-1">
              <span className={label}>Format</span>
              <select className={inputAuto} value={format} onChange={(e) => setFormat(e.target.value as JournalFormat)}>
                {data.formats.map((f) => (
                  <option key={f} value={f}>{FORMAT_TEXT[f].name}</option>
                ))}
              </select>
            </label>
            <label className="grid gap-1">
              <span className={label}>From (optional)</span>
              <input className={inputAuto} type="date" value={start} onChange={(e) => setStart(e.target.value)} />
            </label>
            <label className="grid gap-1">
              <span className={label}>To (optional)</span>
              <input className={inputAuto} type="date" value={end} onChange={(e) => setEnd(e.target.value)} />
            </label>
          </div>
          <p className="text-muted">{FORMAT_TEXT[format].help}</p>
          <div>
            <button type="button" className={btnPrimary} disabled={busy || !data.payable_account || data.waiting.count === 0} onClick={create}>
              {busy ? "Creating…" : "Create journal"}
            </button>
          </div>
          {made && (
            <p className={notice.ok}>
              Created {made.journal_id}: {made.count} {made.count === 1 ? "expense" : "expenses"}, {made.total} {made.currency}.{" "}
              <button type="button" className={btnLink} onClick={() => get(made)}>Download</button>
            </p>
          )}
        </div>
      )}
      {data && data.journals.length === 0 && <p className={notice.info}>No journals yet.</p>}
      {data && data.journals.length > 0 && (
        <ul className="grid gap-3" aria-label="Journals">
          {data.journals.map((j) => (
            <li key={j.journal_id} className={`${card} flex flex-wrap items-center justify-between gap-3 p-4 text-sm`}>
              <div>
                <strong>{j.created_at.slice(0, 10)}</strong> · {FORMAT_TEXT[j.format].name}
                <div className="text-muted">
                  {j.count} {j.count === 1 ? "expense" : "expenses"} · {j.total} {j.currency} · credit to {j.payable} · by {j.created_by}
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {books?.connected && (
                  <button type="button" className={btn} disabled={checking === j.journal_id} onClick={() => void check(j)}>
                    {checking === j.journal_id ? "Reading the books…" : `Check in ${providerName(books.provider)}`}
                  </button>
                )}
                <button type="button" className={btn} onClick={() => get(j)}>Download</button>
              </div>
              {checks[j.journal_id] && (
                <p role="status" className={`basis-full ${typeof checks[j.journal_id] === "string" ? notice.error : (checks[j.journal_id] as BooksCheck).booked === j.count ? notice.ok : notice.warn}`}>
                  {typeof checks[j.journal_id] === "string" ? (checks[j.journal_id] as string) : checkText(checks[j.journal_id] as BooksCheck)}
                </p>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
