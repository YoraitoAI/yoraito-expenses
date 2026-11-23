export interface ActivityItem {
  seq: number;
  ts: string;
  kind: string;
  expense_id: string | null;
  text: string;
}
export interface ActivityFeed {
  items: ActivityItem[];
  latest_seq: number;
}

const KEY = "yoraito-expenses.activity-seen";
type Reader = Pick<Storage, "getItem">;
type Writer = Pick<Storage, "setItem">;

/** The highest log position this person has already looked at, per user, kept in this browser only. */
export function loadSeen(user: string, storage?: Reader): number {
  try {
    const all = JSON.parse((storage ?? localStorage).getItem(KEY) ?? "{}") as Record<string, unknown>;
    const n = all[user.trim()];
    return typeof n === "number" && Number.isFinite(n) && n >= 0 ? n : 0;
  } catch {
    return 0; // storage unavailable or corrupt: everything counts as new, which is the safe direction
  }
}

export function saveSeen(user: string, seq: number, storage?: Writer & Reader): void {
  try {
    const store = storage ?? localStorage;
    const all = JSON.parse(store.getItem(KEY) ?? "{}") as Record<string, number>;
    const me = user.trim();
    if (!me || seq <= (all[me] ?? 0)) return; // never move backwards
    store.setItem(KEY, JSON.stringify({ ...all, [me]: seq }));
  } catch {
    /* a private window may refuse storage; the badge then reappears on the next visit */
  }
}

export const unreadCount = (items: ActivityItem[], seen: number): number => items.filter((i) => i.seq > seen).length;
