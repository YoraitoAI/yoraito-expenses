import type { Identity } from "./identity";

export interface BatchLine {
  expense_id: string;
  owner: string;
  vendor: string | null;
  base_amount: string;
  status: string;
}
export interface Payout {
  owner: string;
  count: number;
  total: string;
}
export interface Batch {
  batch_id: string;
  created_by: string;
  created_at: string;
  method: string;
  scheduled_date: string;
  currency: string;
  total: string;
  lines: BatchLine[];
  payouts: Payout[];
  paid_count: number;
  status: "scheduled" | "partly_paid" | "paid";
}

export const BATCH_STATUS: Record<Batch["status"], string> = { scheduled: "Scheduled", partly_paid: "Partly paid", paid: "Paid" };

/** How many expenses in the batch are still waiting for payment. */
export function owed(b: Batch): number {
  return b.lines.filter((l) => l.status === "scheduled").length;
}

/**
 * Whether to offer "Mark as paid". Finance (or admin) only, and only while something is owed. With segregation on, a
 * person who is paid by the batch is not offered it (the daemon also refuses approvers, and refuses all of these anyway).
 */
export function canPayBatch(b: Batch, id: Identity, segregation = true): boolean {
  const user = id.user.trim();
  if (!user || owed(b) === 0) return false;
  if (!id.roles.some((r) => r === "finance" || r === "admin")) return false;
  return !segregation || !b.payouts.some((p) => p.owner === user);
}
