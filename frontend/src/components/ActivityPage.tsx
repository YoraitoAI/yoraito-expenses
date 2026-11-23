import { useEffect, useState } from "react";
import { type ActivityFeed, loadSeen, saveSeen } from "../activity";
import { api } from "../api";
import type { Identity } from "../identity";
import { card, notice } from "../ui/styles";

const when = (ts: string) => ts.slice(0, 16).replace("T", " ");

export function ActivityPage({ identity, onSeen }: { identity: Identity; onSeen: () => void }) {
  const [feed, setFeed] = useState<ActivityFeed | null>(null);
  const [error, setError] = useState("");
  // What counted as new when the page was opened: it stays highlighted for this visit even though it is marked seen.
  const [seenBefore] = useState(() => loadSeen(identity.user));

  useEffect(() => {
    if (!identity.user.trim()) return;
    api<ActivityFeed>("/api/activity", identity)
      .then((f) => {
        setFeed(f);
        saveSeen(identity.user, f.latest_seq);
        onSeen();
      })
      .catch((e: Error) => setError(e.message));
  }, [identity.user]);

  return (
    <section>
      <h1 className="mb-1 text-2xl font-semibold tracking-tight">Activity</h1>
      <p className="mb-5 text-sm text-muted">What other people did to your expenses, and delegations given to you or taken back. Your own actions are not listed.</p>
      {!identity.user.trim() && <p className={`mb-4 ${notice.warn}`}>Set who you are acting as (top right) to see your activity.</p>}
      {error && <p className={`mb-4 ${notice.error}`}>{error}</p>}
      {!feed && !error && identity.user.trim() && <p className="text-sm text-muted">Loading…</p>}
      {feed && feed.items.length === 0 && <p className={`${card} p-4 text-sm text-muted`}>Nothing has happened yet.</p>}
      {feed && feed.items.length > 0 && (
        <ul className={`${card} divide-y divide-faint`}>
          {feed.items.map((i) => {
            const fresh = i.seq > seenBefore;
            const body = (
              <>
                {fresh && <span className="mr-2 rounded-full bg-mark px-1.5 text-[11px] font-semibold text-mark-ink">new</span>}
                {i.text}
                <span className="block text-xs text-muted">{when(i.ts)}</span>
              </>
            );
            return (
              <li key={i.seq} className="text-sm">
                {i.expense_id ? (
                  <a className="block px-4 py-3 hover:bg-faint" href={`#/expenses/${i.expense_id}`}>
                    {body}
                  </a>
                ) : (
                  <div className="px-4 py-3">{body}</div>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
