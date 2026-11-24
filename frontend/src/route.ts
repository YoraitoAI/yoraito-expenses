/** `#/expenses/<id>` is a detail page, anything else is the list. Hash routing needs no server-side fallback. */
export type Route = { page: "list" } | { page: "new"; receipt?: string } | { page: "mailbox" } | { page: "cards" } | { page: "trips" } | { page: "accounting" } | { page: "queue" } | { page: "budgets" } | { page: "reports" } | { page: "categories" } | { page: "proposals" } | { page: "reimbursements" } | { page: "mileage" } | { page: "delegation" } | { page: "activity" } | { page: "account" } | { page: "users" } | { page: "expense"; id: string };

export function parseRoute(hash: string): Route {
  if (/^#\/new\/?$/.test(hash)) return { page: "new" };
  // A receipt that is already stored (one that came by email) starts an expense from where an upload would.
  const fromReceipt = /^#\/new\?receipt=([0-9a-f]{64})$/.exec(hash);
  if (fromReceipt) return { page: "new", receipt: fromReceipt[1] };
  if (/^#\/mailbox\/?$/.test(hash)) return { page: "mailbox" };
  if (/^#\/cards\/?$/.test(hash)) return { page: "cards" };
  if (/^#\/trips\/?$/.test(hash)) return { page: "trips" };
  if (/^#\/queue\/?$/.test(hash)) return { page: "queue" };
  if (/^#\/accounting\/?$/.test(hash)) return { page: "accounting" };
  if (/^#\/budgets\/?$/.test(hash)) return { page: "budgets" };
  if (/^#\/reports\/?$/.test(hash)) return { page: "reports" };
  if (/^#\/categories\/?$/.test(hash)) return { page: "categories" };
  if (/^#\/proposals\/?$/.test(hash)) return { page: "proposals" };
  if (/^#\/reimbursements\/?$/.test(hash)) return { page: "reimbursements" };
  if (/^#\/mileage\/?$/.test(hash)) return { page: "mileage" };
  if (/^#\/delegation\/?$/.test(hash)) return { page: "delegation" };
  if (/^#\/activity\/?$/.test(hash)) return { page: "activity" };
  if (/^#\/account\/?$/.test(hash)) return { page: "account" };
  if (/^#\/users\/?$/.test(hash)) return { page: "users" };
  const m = /^#\/expenses\/([^/?#]+)/.exec(hash);
  if (!m) return { page: "list" };
  try {
    return { page: "expense", id: decodeURIComponent(m[1]) };
  } catch {
    return { page: "list" }; // a malformed escape in the URL must not crash the page
  }
}
