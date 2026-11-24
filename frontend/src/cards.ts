// Corporate-card statements: charges, what is left to do about each, and what is missing a receipt.

export interface Suggestion {
  expense_id: string;
  vendor: string;
  date: string;
  score: number;
  strong: boolean;
}

export interface CardLine {
  line_id: string;
  date: string;
  description: string;
  amount: string;
  currency: string;
  cardholder: string;
  card_label: string;
  state: "matched" | "suggested" | "unmatched" | "dismissed" | "credit";
  expense_id: string | null;
  dismissed: { by: string; note: string } | null;
  suggestions: Suggestion[];
  missing_receipt: boolean;
  match?: { id: string; vendor: string; status: string; has_receipt: boolean; amount_differs: boolean } | null;
}

export interface CardCounts {
  matched: number;
  suggested: number;
  unmatched: number;
  dismissed: number;
  credit: number;
  missing_receipt: number;
}

export interface CardView {
  lines: CardLine[];
  counts: CardCounts;
}

export interface ImportResult {
  imported: number;
  already_imported: number;
  credits: number;
}

export type Filter = "attention" | "all";

/** What still needs a person: a charge with no expense, a suggestion to confirm, or a matched expense with no receipt. */
export function needsAttention(l: CardLine): boolean {
  return l.state === "suggested" || l.state === "unmatched" || (l.state === "matched" && l.missing_receipt);
}

export function visibleLines(lines: CardLine[], filter: Filter): CardLine[] {
  return filter === "all" ? lines : lines.filter(needsAttention);
}

export const STATE_TEXT: Record<CardLine["state"], string> = {
  matched: "Matched",
  suggested: "Looks like one of your expenses",
  unmatched: "No expense yet",
  dismissed: "No expense needed",
  credit: "Refund or payment",
};

export function importSummary(r: ImportResult): string {
  const parts = [`${r.imported} new ${r.imported === 1 ? "charge" : "charges"} added`];
  if (r.already_imported) parts.push(`${r.already_imported} already on file`);
  if (r.credits) parts.push(`${r.credits} ${r.credits === 1 ? "refund" : "refunds"}`);
  return parts.join(", ") + ".";
}

/** Expenses of the cardholder that could take this charge: not voided, and not already matched to another charge. */
export function matchable<T extends { id: string; owner: string; status: string }>(expenses: T[], line: CardLine, lines: CardLine[]): T[] {
  const taken = new Set(lines.map((l) => l.expense_id).filter(Boolean));
  return expenses.filter((e) => e.owner === line.cardholder && e.status !== "void" && !taken.has(e.id));
}
