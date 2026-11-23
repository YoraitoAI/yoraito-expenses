// Who may do what with an expense, mirroring the daemon's rules (policy.py, states.py). The daemon is the authority:
// it refuses anything not allowed, and the UI shows its message. This module only decides which buttons to show, so a
// person is not offered something that will fail.

import type { Identity } from "./identity";
import type { Expense } from "./types";

export type ActionKey = "submit" | "recall" | "resubmit" | "void" | "approve" | "reject" | "schedule" | "pay";

const hasRole = (id: Identity, role: string) => id.roles.some((r) => r === role || r === "admin");

/** The role that must approve next, or null when nothing is waiting for approval. */
export function nextApprovalRole(e: Expense): string | null {
  return e.status === "submitted" ? (e.levels[e.approvals.length] ?? null) : null;
}

/** Everyone who has approved, counting the person whose authority a delegate used as well as the delegate. */
const approvedBy = (e: Expense, user: string) => e.approvals.some((a) => a.approver === user || a.on_behalf_of === user);

export function canDecide(e: Expense, id: Identity, sod = true): boolean {
  const user = id.user.trim();
  const role = nextApprovalRole(e);
  if (!user || !role) return false;
  const own = hasRole(id, role);
  // A delegate may act for someone else, but never on that person's own expense or one they already approved.
  const proxy = (id.delegated ?? []).some((d) => d.role === role && (!sod || (d.delegator !== e.owner && !approvedBy(e, d.delegator))));
  if (!own && !proxy) return false;
  if (!sod) return true;
  return e.owner !== user && !approvedBy(e, user);
}

/** Finance (or admin) may schedule and pay; with segregation on, never the owner or one of the approvers. */
export function canPay(e: Expense, id: Identity, sod = true): boolean {
  const user = id.user.trim();
  if (!user || !hasRole(id, "finance")) return false;
  return !sod || (e.owner !== user && !approvedBy(e, user));
}

export function availableActions(e: Expense, id: Identity, sod = true): ActionKey[] {
  const user = id.user.trim();
  if (!user) return [];
  const out: ActionKey[] = [];
  if (e.owner === user) {
    if (e.status === "draft") out.push("submit", "void");
    if (e.status === "submitted") out.push("recall");
    if (e.status === "rejected") out.push("resubmit", "void");
  }
  if (canDecide(e, id, sod)) out.push("approve", "reject");
  if (e.status === "approved" && canPay(e, id, sod)) out.push("schedule");
  if (e.status === "scheduled" && canPay(e, id, sod)) out.push("pay");
  return out;
}

export interface Queues {
  toApprove: Expense[];
  toSchedule: Expense[];
  toPay: Expense[];
}

/** What is waiting for this person, oldest first. */
export function queuesFor(expenses: Expense[], id: Identity, sod = true): Queues {
  const oldestFirst = (a: Expense, b: Expense) => a.created_at.localeCompare(b.created_at);
  const pick = (action: ActionKey) => expenses.filter((e) => availableActions(e, id, sod).includes(action)).sort(oldestFirst);
  return { toApprove: pick("approve"), toSchedule: pick("schedule"), toPay: pick("pay") };
}

export const PAYMENT_METHODS = ["ach", "check", "payroll", "card"] as const;
