import { useCallback, useEffect, useState } from "react";
import { type JournalFormat, type JournalList, type JournalMeta, FORMAT_TEXT, SETUP_NOTE, downloadName, skippedText, waitingText } from "../accounting";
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
              <button type="button" className={btn} onClick={() => get(j)}>Download</button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
