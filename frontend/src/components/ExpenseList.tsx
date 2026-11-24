import { useEffect, useState } from "react";
import { api, download } from "../api";
import { canExportEvidence, evidenceUrl, exportUrl, pdfUrl } from "../exports";
import { formatDate, formatMoney } from "../format";
import type { Identity } from "../identity";
import { type Expense, STATUSES } from "../types";
import { btn, card, inputAuto, notice, th } from "../ui/styles";
import { FlagCount, StatusBadge } from "./StatusBadge";
import { SummaryStrip } from "./SummaryStrip";

export function ExpenseList({ identity }: { identity: Identity }) {
  const [status, setStatus] = useState("");
  const [packing, setPacking] = useState(false);
  const [printing, setPrinting] = useState(false);
  const [rows, setRows] = useState<Expense[] | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let current = true;
    setRows(null);
    setError("");
    api<Expense[]>(status ? `/api/expenses?status=${status}` : "/api/expenses", identity)
      .then((data) => current && setRows([...data].reverse()))
      .catch((e: Error) => current && setError(e.message));
    return () => {
      current = false;
    };
  }, [status, identity.user]);

  return (
    <section>
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold tracking-tight">Expenses</h1>
        <div className="flex flex-wrap items-center gap-2">
          <select className={inputAuto} value={status} onChange={(e) => setStatus(e.target.value)} aria-label="filter by status">
            <option value="">All statuses</option>
            {STATUSES.map((s) => (
              <option key={s}>{s}</option>
            ))}
          </select>
          <a className={btn} href={exportUrl(status)} download="expenses.csv">
            Export CSV
          </a>
          <a className={btn} href={exportUrl(status, "xlsx")} download="expenses.xlsx">
            Export Excel
          </a>
          <button
            className={btn}
            disabled={printing || !identity.user.trim()}
            title={canExportEvidence(identity) ? "A printable PDF with these expenses, totals and the receipt images" : "A printable PDF with these expenses and totals"}
            onClick={() => {
              setPrinting(true);
              setError("");
              download(pdfUrl(status, identity), identity, "expense-report.pdf")
                .catch((e: Error) => setError(e.message))
                .finally(() => setPrinting(false));
            }}
          >
            {printing ? "Preparing…" : "Export PDF"}
          </button>
          {canExportEvidence(identity) && (
            <button
              className={btn}
              disabled={packing}
              title="A ZIP with these expenses, their receipts, their approval history and a manifest of hashes"
              onClick={() => {
                setPacking(true);
                setError("");
                download(evidenceUrl(status), identity, "evidence-pack.zip")
                  .catch((e: Error) => setError(e.message))
                  .finally(() => setPacking(false));
              }}
            >
              {packing ? "Preparing…" : "Evidence pack"}
            </button>
          )}
        </div>
      </div>
      <SummaryStrip identity={identity} />
      {error && <p className={notice.error}>{error}</p>}
      {!error && rows === null && <p className="text-sm text-muted">Loading…</p>}
      {rows && rows.length === 0 && <p className={`${card} p-6 text-sm text-muted`}>No expenses{status ? ` that are ${status}` : " yet"}.</p>}
      {rows && rows.length > 0 && (
        <div className={`${card} overflow-x-auto`}>
          <table className="w-full min-w-[640px] text-sm">
            <thead>
              <tr className="border-b border-rule">
                <th className={th}>Date</th>
                <th className={th}>Vendor</th>
                <th className={`${th} text-right`}>Amount</th>
                <th className={th}>Status</th>
                <th className={th}>Flags</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((e) => (
                <tr key={e.id} className="border-b border-faint last:border-0 hover:bg-faint/60">
                  <td className="whitespace-nowrap px-3.5 py-3 tabular-nums">{formatDate(e.date)}</td>
                  <td className="px-3.5 py-3">
                    <a className="font-medium text-ink hover:text-action hover:underline" href={`#/expenses/${e.id}`}>
                      {e.vendor || "(no vendor)"}
                    </a>
                    <div className="text-xs text-muted">{e.owner}</div>
                  </td>
                  <td className="whitespace-nowrap px-3.5 py-3 text-right tabular-nums">
                    {formatMoney(e.amount, e.currency)}
                    {e.currency !== e.base_currency && <div className="text-xs text-muted">{formatMoney(e.base_amount, e.base_currency)}</div>}
                  </td>
                  <td className="px-3.5 py-3">
                    <StatusBadge status={e.status} />
                  </td>
                  <td className="px-3.5 py-3">
                    <FlagCount count={e.flags.length} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
