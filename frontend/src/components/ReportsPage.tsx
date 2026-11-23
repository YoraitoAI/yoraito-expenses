import { useEffect, useState } from "react";
import { api } from "../api";
import { formatMoney } from "../format";
import type { Identity } from "../identity";
import { ALL_STATUSES, GROUPS, type Report, SPEND_STATUSES, reportQuery, validateRange } from "../insights";
import { sharePercent } from "../money";

const input = "min-h-[38px] rounded-lg border border-rule bg-surface px-2.5 py-1.5 text-sm text-ink";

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
      <div className="mb-4 flex flex-wrap items-end gap-4 rounded-card border border-rule bg-surface p-4">
        <label className="text-xs text-muted">Group by<br />
          <select className={input} value={groupBy} onChange={(e) => setGroupBy(e.target.value)} aria-label="group by">
            {GROUPS.map((g) => <option key={g.key} value={g.key}>{g.label}</option>)}
          </select>
        </label>
        <label className="text-xs text-muted">From<br /><input className={input} placeholder="YYYY-MM-DD" value={start} onChange={(e) => setStart(e.target.value)} aria-label="from date" /></label>
        <label className="text-xs text-muted">To<br /><input className={input} placeholder="YYYY-MM-DD" value={end} onChange={(e) => setEnd(e.target.value)} aria-label="to date" /></label>
        <fieldset className="text-xs text-muted">
          <legend>Counting</legend>
          <div className="flex flex-wrap gap-x-3">
            {ALL_STATUSES.map((s) => (
              <label key={s} className="flex min-h-[36px] items-center gap-1.5 text-sm text-ink">
                <input type="checkbox" checked={statuses.includes(s)} onChange={() => toggle(s)} /> {s}
              </label>
            ))}
          </div>
        </fieldset>
      </div>
      {rangeError && <p className="mb-4 rounded bg-bad-soft p-3 text-sm text-bad">{rangeError}</p>}
      {error && <p className="mb-4 rounded bg-bad-soft p-3 text-sm text-bad">{error}</p>}
      {!onlySpend && <p className="mb-4 rounded bg-warn-soft p-3 text-xs text-warn">This is not only spend: it also counts {statuses.filter((s) => !SPEND_STATUSES.includes(s as never)).join(", ") || "fewer statuses"}. Spend means approved, scheduled and paid.</p>}
      {!report && !error && !rangeError && <p className="text-sm text-muted">Loading…</p>}
      {report && (
        <table className="w-full overflow-hidden rounded-card border border-rule bg-surface text-left text-sm">
          <thead className="bg-faint text-xs uppercase text-muted">
            <tr><th className="px-3 py-2">{GROUPS.find((g) => g.key === report.group_by)?.label}</th><th className="px-3 py-2 text-right">Expenses</th><th className="px-3 py-2 text-right">Total</th><th className="w-1/3 px-3 py-2">Share</th></tr>
          </thead>
          <tbody>
            {report.rows.length === 0 && <tr><td colSpan={4} className="px-3 py-4 text-muted">Nothing matches.</td></tr>}
            {report.rows.map((r) => {
              const share = sharePercent(r.total, report.total);
              return (
                <tr key={r.key} className="border-t border-faint">
                  <td className="px-3 py-2">{r.key}</td>
                  <td className="px-3 py-2 text-right tabular-nums">{r.count}</td>
                  <td className="px-3 py-2 text-right tabular-nums">{formatMoney(r.total, report.base_currency ?? currency)}</td>
                  <td className="px-3 py-2">
                    {share !== null && (
                      <div className="flex items-center gap-2">
                        <div className="h-2 flex-1 overflow-hidden rounded-full bg-faint"><div className="h-full bg-action" style={{ width: `${share}%` }} /></div>
                        <span className="w-12 text-right text-xs tabular-nums text-muted">{share}%</span>
                      </div>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
          {report.rows.length > 0 && (
            <tfoot className="border-t border-rule bg-faint font-medium">
              <tr><td className="px-3 py-2">Total</td><td className="px-3 py-2 text-right tabular-nums">{report.count}</td><td className="px-3 py-2 text-right tabular-nums">{formatMoney(report.total, report.base_currency ?? currency)}</td><td /></tr>
            </tfoot>
          )}
        </table>
      )}
    </section>
  );
}
