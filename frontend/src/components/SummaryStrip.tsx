import { useEffect, useState } from "react";
import { api } from "../api";
import { groupDigits } from "../format";
import type { Identity } from "../identity";
import type { Config, Summary } from "../types";
import { Meter } from "../ui/Meter";
import { card } from "../ui/styles";

const BUDGET_NOTE = {
  ok: "On track",
  warn: "Past the flag line: new expenses are flagged",
  over: "At the limit: new expenses need finance approval",
} as const;

function Stat({ label, children, note }: { label: string; children: React.ReactNode; note?: React.ReactNode }) {
  return (
    <div className={`${card} min-w-0 p-4`}>
      <p className="text-xs text-muted">{label}</p>
      <div className="mt-1 break-words text-2xl font-semibold tabular-nums tracking-tight">{children}</div>
      {note && <p className="mt-1 text-xs text-muted">{note}</p>}
    </div>
  );
}

/** The few numbers worth seeing before reading the list. They are computed by the daemon, in exact decimals. */
export function SummaryStrip({ identity }: { identity: Identity }) {
  const [summary, setSummary] = useState<Summary | null>(null);
  const [lines, setLines] = useState({ warn: 80, block: 100 });

  useEffect(() => {
    let current = true;
    api<Summary>("/api/summary", identity).then((s) => current && setSummary(s)).catch(() => current && setSummary(null));
    api<Config>("/api/config", identity)
      .then((c) => current && setLines({ warn: Number(c.budget_warn_pct) || 80, block: Number(c.budget_block_pct) || 100 }))
      .catch(() => undefined);
    return () => {
      current = false;
    };
  }, [identity.user]);

  if (!summary) return <div className="mb-6 h-[104px]" aria-hidden="true" />; // keeps the page from jumping when it arrives
  const money = (total: string) => (
    <>
      {groupDigits(total)} <span className="text-sm font-medium text-muted">{summary.base_currency}</span>
    </>
  );
  const b = summary.budget;
  return (
    <section aria-label="Summary" className="mb-6 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
      <Stat label="Awaiting approval" note={`${summary.awaiting_approval.count} expense${summary.awaiting_approval.count === 1 ? "" : "s"}`}>
        {money(summary.awaiting_approval.total)}
      </Stat>
      <Stat label="Approved, not yet paid" note={`${summary.approved_unpaid.count} expense${summary.approved_unpaid.count === 1 ? "" : "s"}`}>
        {money(summary.approved_unpaid.total)}
      </Stat>
      <Stat label="Flagged for a look" note="active expenses with a policy flag">
        {summary.flagged.count}
      </Stat>
      <Stat label={b ? `${b.period} budget` : "Budget"} note={b ? BUDGET_NOTE[b.state] : <a className="text-action hover:underline" href="#/budgets">No budget covers this period</a>}>
        {b ? (
          <>
            <span>{b.pct}%</span>
            <div className="mt-2">
              <Meter pct={b.pct} state={b.state} warnAt={lines.warn} blockAt={lines.block} label={`${b.period} budget used`} />
            </div>
          </>
        ) : (
          <span className="text-muted">—</span>
        )}
      </Stat>
    </section>
  );
}
