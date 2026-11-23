import { useEffect, useState } from "react";
import { api } from "../api";
import { formatMoney } from "../format";
import type { Identity } from "../identity";
import { ALL_STATUSES, GROUPS, type Report, SPEND_STATUSES, reportQuery, validateRange } from "../insights";
import { sharePercent } from "../money";

const input = "rounded border border-slate-300 px-2 py-1.5 text-sm";

export function ReportsPage({ identity, currency }: { identity: Identity; currency: string }) {
  const [groupBy, setGroupBy] = useState<string>(GROUPS[0].key);
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [statuses, setStatuses] = useState<string[]>([...SPEND_STATUSES]);
  const [report, setReport] = useState<Report | null>(null);
  const [error, setError] = useState("");
  const rangeError = validateRange(start.trim(), end.trim());

  useEffect(() => {
    if (rangeError) return;
    let current = true;
    setReport(null);
    setError("");
    api<Report>(`/api/reports/summary?${reportQuery({ groupBy, start: start.trim(), end: end.trim(), statuses })}`, identity)
      .then((r) => current && setReport(r))
      .catch((e: Error) => current && setError(e.message));
    return () => {
      current = false;
    };
  }, [groupBy, start, end, statuses.join(","), identity.user]);

  const toggle = (s: string) => setStatuses((cur) => (cur.includes(s) ? cur.filter((x) => x !== s) : [...cur, s]));
  const onlySpend = statuses.length === SPEND_STATUSES.length && SPEND_STATUSES.every((s) => statuses.includes(s));

  return (
    <section>
      <h2 className="mb-4 text-lg font-semibold">Spend</h2>
      <div className="mb-4 flex flex-wrap items-end gap-4 rounded-lg bg-white p-4 shadow-sm">
        <label className="text-xs text-slate-600">Group by<br />
          <select className={input} value={groupBy} onChange={(e) => setGroupBy(e.target.value)} aria-label="group by">
            {GROUPS.map((g) => <option key={g.key} value={g.key}>{g.label}</option>)}
          </select>
        </label>
        <label className="text-xs text-slate-600">From<br /><input className={input} placeholder="YYYY-MM-DD" value={start} onChange={(e) => setStart(e.target.value)} aria-label="from date" /></label>
        <label className="text-xs text-slate-600">To<br /><input className={input} placeholder="YYYY-MM-DD" value={end} onChange={(e) => setEnd(e.target.value)} aria-label="to date" /></label>
        <fieldset className="text-xs text-slate-600">
          <legend>Counting</legend>
          <div className="flex flex-wrap gap-x-3">
            {ALL_STATUSES.map((s) => (
              <label key={s} className="flex items-center gap-1 text-sm text-slate-800">
                <input type="checkbox" checked={statuses.includes(s)} onChange={() => toggle(s)} /> {s}
              </label>
            ))}
          </div>
        </fieldset>
      </div>
      {rangeError && <p className="mb-4 rounded bg-red-50 p-3 text-sm text-red-800">{rangeError}</p>}
      {error && <p className="mb-4 rounded bg-red-50 p-3 text-sm text-red-800">{error}</p>}
      {!onlySpend && <p className="mb-4 rounded bg-amber-50 p-3 text-xs text-amber-900">This is not only spend: it also counts {statuses.filter((s) => !SPEND_STATUSES.includes(s as never)).join(", ") || "fewer statuses"}. Spend means approved, scheduled and paid.</p>}
      {!report && !error && !rangeError && <p className="text-sm text-slate-500">Loading…</p>}
      {report && (
        <table className="w-full overflow-hidden rounded-lg bg-white text-left text-sm shadow-sm">
          <thead className="bg-slate-100 text-xs uppercase text-slate-500">
            <tr><th className="px-3 py-2">{GROUPS.find((g) => g.key === report.group_by)?.label}</th><th className="px-3 py-2 text-right">Expenses</th><th className="px-3 py-2 text-right">Total</th><th className="w-1/3 px-3 py-2">Share</th></tr>
          </thead>
          <tbody>
            {report.rows.length === 0 && <tr><td colSpan={4} className="px-3 py-4 text-slate-500">Nothing matches.</td></tr>}
            {report.rows.map((r) => {
              const share = sharePercent(r.total, report.total);
              return (
                <tr key={r.key} className="border-t border-slate-100">
                  <td className="px-3 py-2">{r.key}</td>
                  <td className="px-3 py-2 text-right tabular-nums">{r.count}</td>
                  <td className="px-3 py-2 text-right tabular-nums">{formatMoney(r.total, report.base_currency ?? currency)}</td>
                  <td className="px-3 py-2">
                    {share !== null && (
                      <div className="flex items-center gap-2">
                        <div className="h-2 flex-1 overflow-hidden rounded-full bg-slate-100"><div className="h-full bg-blue-600" style={{ width: `${share}%` }} /></div>
                        <span className="w-12 text-right text-xs tabular-nums text-slate-500">{share}%</span>
                      </div>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
          {report.rows.length > 0 && (
            <tfoot className="border-t border-slate-200 bg-slate-50 font-medium">
              <tr><td className="px-3 py-2">Total</td><td className="px-3 py-2 text-right tabular-nums">{report.count}</td><td className="px-3 py-2 text-right tabular-nums">{formatMoney(report.total, report.base_currency ?? currency)}</td><td /></tr>
            </tfoot>
          )}
        </table>
      )}
    </section>
  );
}
