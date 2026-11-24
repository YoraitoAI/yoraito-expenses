// Shapes returned by the daemon. Money fields are exact decimal strings, never numbers.
import type { BudgetPosition } from "./insights";
export type Status = "draft" | "submitted" | "approved" | "rejected" | "scheduled" | "paid" | "void";
export const STATUSES: Status[] = ["draft", "submitted", "approved", "rejected", "scheduled", "paid", "void"];

export interface Approval {
  approver: string;
  level: number;
  role: string;
  comment?: string;
  ts: string;
  /** Set when a delegate decided using someone else's authority: that someone's id. */
  on_behalf_of?: string;
  delegation_id?: string;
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
  trip_id?: string | null;
  description?: string;
  receipt_sha256?: string | null;
  levels: string[];
  approvals: Approval[];
  flags: string[];
  duplicates?: Duplicate[];
  reject_reason?: string;
  batch_id?: string | null;
  method?: string | null;
  scheduled_date?: string | null;
  paid_date?: string | null;
  payment_reference?: string | null;
  paid_by?: string | null;
  created_at: string;
  updated_at: string;
}

export interface Config {
  base_currency: string;
  receipt_required_over: string;
  max_receipt_bytes: number;
  segregation_of_duties: boolean;
  budget_warn_pct: string;
  budget_block_pct: string;
  /** Base currency per unit of distance. "0" means the company has not set mileage claims up. */
  mileage_rate: string;
  mileage_unit: string;
  /** null unless the company turned AI help on. Never carries a key or an address. */
  ai: AiInfo | null;
}
export interface AiInfo {
  mode: "local" | "cloud";
  provider: string;
  model: string;
  /** Whether the model really runs on this computer, so the receipt text never leaves it. */
  local: boolean;
}
export interface Category {
  category_id: string;
  name: string;
}
export interface UploadResult {
  sha256: string;
  media_type: string;
  already_stored: boolean;
  scan_status: string;
  duplicates: Duplicate[];
  /** Signed-in installs: duplicates on expenses this person may not read. Counted, never named. */
  hidden_duplicates?: number;
}

export interface Summary {
  base_currency: string;
  awaiting_approval: { count: number; total: string };
  approved_unpaid: { count: number; total: string };
  flagged: { count: number };
  budget: BudgetPosition | null;
}
