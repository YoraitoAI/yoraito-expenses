// Which pages are worth offering someone who is signed in. The daemon is the authority and refuses (or returns nothing for)
// anything a role may not read; this only keeps the navigation from offering pages that would be empty or refused.

const NEEDS: Record<string, readonly string[]> = {
  "#/budgets": ["manager", "finance", "cfo", "admin"], // budgets are for those who approve or handle money
  "#/reimbursements": ["finance", "cfo", "admin"], // payment batches show every payout
  "#/accounting": ["finance", "cfo", "admin"], // journals are the books
};

/** Whether a nav link is worth showing to someone with these roles. Links with no stated need are for everyone. */
export function canOpen(href: string, roles: readonly string[]): boolean {
  const needs = NEEDS[href];
  return !needs || roles.some((r) => needs.includes(r));
}
