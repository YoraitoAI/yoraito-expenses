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
