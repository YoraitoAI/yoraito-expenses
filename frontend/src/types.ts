// Shapes returned by the daemon. Money fields are exact decimal strings, never numbers.

export type Status = "draft" | "submitted" | "approved" | "rejected" | "scheduled" | "paid" | "void";
export const STATUSES: Status[] = ["draft", "submitted", "approved", "rejected", "scheduled", "paid", "void"];

export interface Approval {
  approver: string;
  level: number;
  role: string;
  comment?: string;
  ts: string;
}

export interface Duplicate {
  expense_id: string;
  kind: string;
  reason: string;
}

export interface Expense {
  id: string;
  owner: string;
  status: Status;
  vendor: string;
  date: string;
  amount: string;
  currency: string;
  base_amount: string;
  base_currency: string;
  fx_rate: string;
  category_id?: string | null;
  department?: string | null;
  project_id?: string | null;
  description?: string;
  receipt_sha256?: string | null;
  levels: string[];
  approvals: Approval[];
  flags: string[];
  duplicates?: Duplicate[];
  reject_reason?: string;
  created_at: string;
  updated_at: string;
}
