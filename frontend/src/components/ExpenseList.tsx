import { useEffect, useState } from "react";
import { api } from "../api";
import { formatDate, formatMoney } from "../format";
import type { Identity } from "../identity";
import { type Expense, STATUSES } from "../types";
import { StatusBadge } from "./StatusBadge";

export function ExpenseList({ identity }: { identity: Identity }) {
  const [status, setStatus] = useState("");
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
      <div className="mb-4 flex items-center justify-between">
        <h2 className="text-lg font-semibold">Expenses</h2>
        <select
          className="rounded border border-slate-300 px-2 py-1 text-sm"
          value={status}
          onChange={(e) => setStatus(e.target.value)}
          aria-label="filter by status"
        >
          <option value="">All statuses</option>
          {STATUSES.map((s) => (
            <option key={s}>{s}</option>
          ))}
        </select>
      </div>
      {error && <p className="rounded bg-red-50 p-3 text-sm text-red-800">{error}</p>}
      {!error && rows === null && <p className="text-sm text-slate-500">Loading…</p>}
      {rows && rows.length === 0 && <p className="text-sm text-slate-500">No expenses{status ? ` that are ${status}` : ""}.</p>}
      {rows && rows.length > 0 && (
        <table className="w-full overflow-hidden rounded-lg bg-white text-left text-sm shadow-sm">
          <thead className="bg-slate-100 text-xs uppercase text-slate-500">
            <tr>
              <th className="px-3 py-2">Date</th>
              <th className="px-3 py-2">Vendor</th>
              <th className="px-3 py-2 text-right">Amount</th>
              <th className="px-3 py-2">Status</th>
              <th className="px-3 py-2">Flags</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((e) => (
              <tr key={e.id} className="border-t border-slate-100 hover:bg-slate-50">
                <td className="px-3 py-2 whitespace-nowrap">{formatDate(e.date)}</td>
                <td className="px-3 py-2">
                  <a className="text-blue-700 hover:underline" href={`#/expenses/${e.id}`}>
                    {e.vendor || "(no vendor)"}
                  </a>
                  <div className="text-xs text-slate-500">{e.owner}</div>
                </td>
                <td className="px-3 py-2 text-right tabular-nums">
                  {formatMoney(e.amount, e.currency)}
                  {e.currency !== e.base_currency && (
                    <div className="text-xs text-slate-500">{formatMoney(e.base_amount, e.base_currency)}</div>
                  )}
                </td>
                <td className="px-3 py-2">
                  <StatusBadge status={e.status} />
                </td>
                <td className="px-3 py-2 text-xs text-amber-700">{e.flags.length > 0 ? `${e.flags.length} flag${e.flags.length > 1 ? "s" : ""}` : ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
