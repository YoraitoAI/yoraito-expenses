// Logic for the budgets and spend-report pages, kept free of React so it can be tested.

import { isPositiveDecimal, isRealDate } from "./capture";

export interface BudgetPosition {
  budget_id: string;
  period: string;
  category_id: string | null;
  project_id: string | null;
  department: string | null;
  amount: string;
  committed: string;
  pending: string;
  remaining: string;
  pct: string;
  state: "ok" | "warn" | "over";
}

export interface ReportRow {
  key: string;
  count: number;
  total: string;
}
export interface Report {
  group_by: string;
  base_currency: string | null;
  rows: ReportRow[];
  total: string;
  count: number;
}

const PERIOD = /^\d{4}(-(0[1-9]|1[0-2])|-Q[1-4])?$/;

export interface BudgetForm {
  period: string;
  amount: string;
  category_id: string;
  project_id: string;
  department: string;
}

export function validateBudget(form: BudgetForm): Partial<Record<"period" | "amount", string>> {
  const errors: Partial<Record<"period" | "amount", string>> = {};
  if (!PERIOD.test(form.period.trim())) errors.period = "Use a year (2026), a quarter (2026-Q4) or a month (2026-11).";
  if (!isPositiveDecimal(form.amount.trim())) errors.amount = "Use digits and a dot, like 5000.00, greater than zero.";
  return errors;
}

export function budgetPayload(form: BudgetForm): Record<string, string> {
  const payload: Record<string, string> = { period: form.period.trim(), amount: form.amount.trim() };
  for (const key of ["category_id", "project_id", "department"] as const) if (form[key].trim()) payload[key] = form[key].trim();
  return payload;
}

/** Words for a budget's scope: what it covers besides the period. */
export function scopeLabel(b: Pick<BudgetPosition, "category_id" | "project_id" | "department">): string {
  const parts = [b.category_id && `category ${b.category_id}`, b.project_id && `project ${b.project_id}`, b.department && `department ${b.department}`];
  return parts.filter(Boolean).join(", ") || "everything";
}

/** Width of a progress bar (0-100) for a percent string. Drawing only: the figure shown to people is the string itself. */
export function barPercent(pct: string): number {
  const value = Number.parseFloat(pct);
  return Number.isFinite(value) && value > 0 ? Math.min(100, value) : 0;
}

export const GROUPS = [
  { key: "category_id", label: "Category" },
  { key: "gl_account", label: "GL account" },
  { key: "vendor", label: "Vendor" },
  { key: "department", label: "Department" },
  { key: "project_id", label: "Project" },
  { key: "owner", label: "Employee" },
  { key: "month", label: "Month" },
  { key: "status", label: "Status" },
] as const;

export const SPEND_STATUSES = ["approved", "scheduled", "paid"] as const;
export const ALL_STATUSES = ["draft", "submitted", "approved", "rejected", "scheduled", "paid", "void"] as const;

export interface ReportOptions {
  groupBy: string;
  start: string;
  end: string;
  statuses: string[];
}

export function validateRange(start: string, end: string): string | null {
  if (start && !isRealDate(start)) return "The start date must look like 2026-11-01.";
  if (end && !isRealDate(end)) return "The end date must look like 2026-11-30.";
  if (start && end && start > end) return "The start date is after the end date.";
  return null;
}

export function reportQuery(o: ReportOptions): string {
  const q = new URLSearchParams({ group_by: o.groupBy });
  if (o.start) q.set("start", o.start);
  if (o.end) q.set("end", o.end);
  if (o.statuses.length > 0) q.set("statuses", o.statuses.join(","));
  return q.toString();
}
