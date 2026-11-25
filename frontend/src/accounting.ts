// Accounting journals: approved expenses turned into balanced entries an accountant imports, once.

export type JournalFormat = "csv" | "xero" | "quickbooks";

export interface Skipped {
  id: string;
  vendor: string;
  owner: string;
  date: string;
  reason: string;
}

export interface JournalMeta {
  journal_id: string;
  created_by: string;
  created_at: string;
  format: JournalFormat;
  count: number;
  total: string;
  currency: string;
  payable: string;
}

export interface JournalList {
  payable_account: string | null;
  formats: JournalFormat[];
  waiting: { count: number; total: string };
  skipped: Skipped[];
  journals: JournalMeta[];
}

export const FORMAT_TEXT: Record<JournalFormat, { name: string; help: string; file: string }> = {
  csv: { name: "Plain CSV", help: "One line per posting with a debit or a credit. Opens in any spreadsheet.", file: "csv" },
  xero: { name: "Xero manual journal", help: "The columns of Xero's manual journal import. Try a small one first.", file: "csv" },
  quickbooks: { name: "QuickBooks (IIF)", help: "A general journal for QuickBooks Desktop. Try a small one first.", file: "iif" },
};

export function waitingText(w: JournalList["waiting"], currency: string): string {
  if (w.count === 0) return "Nothing is waiting: every approved expense is already in a journal.";
  return `${w.count} approved ${w.count === 1 ? "expense" : "expenses"} (${w.total} ${currency}) will go into the next journal.`;
}

export function skippedText(n: number): string {
  return `${n} approved ${n === 1 ? "expense cannot" : "expenses cannot"} be exported yet. Their category has no GL account; they stay waiting and are never posted to a guessed account.`;
}

export function downloadName(j: Pick<JournalMeta, "journal_id" | "format">): string {
  return `${j.journal_id}-${j.format}.${FORMAT_TEXT[j.format].file}`;
}

export const SETUP_NOTE = "Set the account the credit side books to (for example your employee reimbursements payable account) as YORAITO_GL_PAYABLE, then restart. Until then a journal cannot be created.";

// ── the link to the company's accounting system (read only) ──────────────────────────────────────────────────────

export interface BooksAccount {
  code: string;
  name: string;
  type: string;
  is_expense: boolean;
}

export type BooksLink = { connected: false } | { connected: true; provider: string; organisation: string; synced_at: number | null; accounts: number; chart: BooksAccount[] };

export interface BooksCheck {
  provider: string;
  booked: number;
  different: number;
  missing: number;
  entries: { expense_id: string; narration: string; status: "booked" | "different" | "missing"; lines_expected: number; lines_found: number }[];
}

const PROVIDER_NAME: Record<string, string> = { xero: "Xero", quickbooks: "QuickBooks" };
export const providerName = (p: string): string => PROVIDER_NAME[p] ?? p;

/** What a person is told after reading the books back. "Missing" is only said when the ledger was read and the entry is not in it. */
export function checkText(c: BooksCheck): string {
  const where = providerName(c.provider);
  const total = c.booked + c.different + c.missing;
  if (total === 0) return "Nothing to check.";
  if (c.booked === total) return `All ${total} ${total === 1 ? "expense is" : "expenses are"} booked in ${where}.`;
  const parts = [`${c.booked} of ${total} booked in ${where}`];
  if (c.different) parts.push(`${c.different} found but not as exported`);
  if (c.missing) parts.push(`${c.missing} not found yet`);
  return parts.join(", ") + ".";
}

/** The accounts a category's GL code can be chosen from: expense accounts first, then the rest, each as "code · name". */
export function glChoices(chart: BooksAccount[], current: string): { code: string; label: string }[] {
  const ordered = [...chart.filter((a) => a.is_expense), ...chart.filter((a) => !a.is_expense)];
  const out = ordered.map((a) => ({ code: a.code, label: `${a.code} · ${a.name}` }));
  if (current && !chart.some((a) => a.code === current)) out.unshift({ code: current, label: `${current} · not in your books` });
  return out;
}

export function syncedText(at: number | null): string {
  return at === null ? "chart not read yet" : `chart read ${new Date(at * 1000).toLocaleString()}`;
}
