/** `#/expenses/<id>` is a detail page, anything else is the list. Hash routing needs no server-side fallback. */
export type Route = { page: "list" } | { page: "new" } | { page: "queue" } | { page: "expense"; id: string };

export function parseRoute(hash: string): Route {
  if (/^#\/new\/?$/.test(hash)) return { page: "new" };
  if (/^#\/queue\/?$/.test(hash)) return { page: "queue" };
  const m = /^#\/expenses\/([^/?#]+)/.exec(hash);
  if (!m) return { page: "list" };
  try {
    return { page: "expense", id: decodeURIComponent(m[1]) };
  } catch {
    return { page: "list" }; // a malformed escape in the URL must not crash the page
  }
}
