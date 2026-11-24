import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import type { Identity } from "../identity";
import { type MailboxLedger, outcomeText, outcomeTone, receiptLink } from "../mailbox";
import { btn, card, notice } from "../ui/styles";

const REFRESH_MS = 30000;
const tone = { ok: "bg-ok-soft text-ok", quiet: "bg-faint text-muted", warn: "bg-warn-soft text-warn" };

export function MailboxPage({ identity }: { identity: Identity }) {
  const [ledger, setLedger] = useState<MailboxLedger | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    api<MailboxLedger>("/api/mailbox", identity)
      .then((l) => {
        setLedger(l);
        setError("");
      })
      .catch((e: Error) => setError(e.message));
  }, [identity.user]);

  useEffect(() => {
    load();
    const t = setInterval(load, REFRESH_MS);
    return () => clearInterval(t);
  }, [load]);

  return (
    <section>
      <div className="mb-1 flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold tracking-tight">Inbox</h1>
        <button type="button" className={btn} onClick={load}>
          Refresh
        </button>
      </div>
      <p className="mb-5 text-sm text-muted">
        Receipts you email to the company receipts address. Each one arrives here to turn into an expense; nothing is created until you confirm it.
      </p>
      {error && <p className={`mb-4 ${notice.error}`}>{error}</p>}
      {ledger && !ledger.enabled && <p className={notice.info}>Receipts by email is not set up on this install. An administrator can turn it on; see the README, "Receipts by email".</p>}
      {ledger?.last_error && <p className={`mb-4 ${notice.warn}`}>The mailbox could not be read the last time it was checked: {ledger.last_error}. It tries again by itself.</p>}
      {ledger?.enabled && ledger.entries.length === 0 && !ledger.last_error && <p className={notice.info}>Nothing has arrived yet. Forward a receipt as an attachment, or paste an order confirmation into an email.</p>}
      {ledger && ledger.entries.length > 0 && (
        <ul className="grid gap-3" aria-label="Messages">
          {ledger.entries.map((m) => (
            <li key={`${m.uid}:${m.message_id}`} className={`${card} grid gap-3 p-4 text-sm`}>
              <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                <span className={`rounded-full px-2 py-0.5 text-xs ${tone[outcomeTone(m.outcome)]}`}>{outcomeText(m.outcome)}</span>
                <strong className="break-words">{m.subject || "(no subject)"}</strong>
              </div>
              <div className="break-words text-muted">
                {m.from || "unknown sender"}
                {m.date ? ` · ${m.date}` : ""}
                {m.user ? ` · for ${m.user}` : ""}
                {m.from_body ? " · receipt was written in the message" : ""}
              </div>
              {m.receipts.length > 0 && m.user !== identity.user && (
                <p className="text-muted">
                  {m.receipts.length === 1 ? "1 receipt" : `${m.receipts.length} receipts`} saved to {m.user}'s account. Only they can open it until it is on an expense.
                </p>
              )}
              {m.receipts.length > 0 && m.user === identity.user && (
                <ul className="flex flex-wrap gap-3" aria-label="Receipts from this message">
                  {m.receipts.map((sha) => (
                    <li key={sha} className="grid w-36 gap-2">
                      <a href={`/api/receipts/${sha}/file`} target="_blank" rel="noreferrer" aria-label="Open the receipt file">
                        <img src={`/api/receipts/${sha}/preview`} alt="Receipt" loading="lazy" className="h-28 w-36 rounded-lg border border-rule bg-faint object-cover object-top" />
                      </a>
                      <a href={receiptLink(sha)} className={btn}>
                        Make an expense
                      </a>
                    </li>
                  ))}
                </ul>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
