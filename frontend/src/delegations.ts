import type { Delegated, Identity } from "./identity";

export type DelegationStatus = "active" | "upcoming" | "expired" | "revoked";

export interface Delegation {
  delegation_id: string;
  delegator: string;
  delegate: string;
  role: string;
  start: string;
  end: string;
  status: DelegationStatus;
  revoked_by: string | null;
}

export const DELEGABLE_ROLES = ["manager", "finance", "cfo"] as const;
/** Mirrors the daemon's limit. */
export const MAX_DAYS = 90;

/** The authority other people have handed to ``user`` that is in force today. */
export function delegatedTo(list: Delegation[], user: string): Delegated[] {
  const me = user.trim();
  if (!me) return [];
  return list.filter((d) => d.delegate === me && d.status === "active").map((d) => ({ role: d.role, delegator: d.delegator }));
}

/** The approving roles this person holds and so may hand on. Admin is not delegable. */
export function rolesToDelegate(id: Identity): string[] {
  return DELEGABLE_ROLES.filter((r) => id.roles.includes(r));
}

export interface DelegationForm {
  delegate: string;
  role: string;
  start: string;
  end: string;
}

const DAY_MS = 86_400_000;
const isDate = (s: string) => /^\d{4}-\d{2}-\d{2}$/.test(s) && !Number.isNaN(Date.parse(`${s}T00:00:00Z`));
/** Whole days from a to b, counting both ends (one day if they are equal). Dates are plain YYYY-MM-DD, compared in UTC. */
const inclusiveDays = (a: string, b: string) => Math.round((Date.parse(`${b}T00:00:00Z`) - Date.parse(`${a}T00:00:00Z`)) / DAY_MS) + 1;

export function validateDelegation(f: DelegationForm, me: string, today: string): Partial<Record<keyof DelegationForm, string>> {
  const errors: Partial<Record<keyof DelegationForm, string>> = {};
  if (!f.delegate.trim()) errors.delegate = "Who is covering for you?";
  else if (f.delegate.trim() === me.trim()) errors.delegate = "You cannot delegate to yourself.";
  if (!f.role) errors.role = "Choose which role to hand over.";
  if (!isDate(f.start)) errors.start = "Pick the first day.";
  if (!isDate(f.end)) errors.end = "Pick the last day.";
  else if (isDate(f.start) && f.end < f.start) errors.end = "The last day is before the first.";
  else if (f.end < today) errors.end = "That period is already over.";
  else if (isDate(f.start) && inclusiveDays(f.start, f.end) > MAX_DAYS) errors.end = `At most ${MAX_DAYS} days.`;
  return errors;
}

/** Whether to offer "Revoke": the person who gave it (the daemon also allows an admin), while it still does anything. */
export function canRevoke(d: Delegation, id: Identity): boolean {
  const user = id.user.trim();
  return (d.status === "active" || d.status === "upcoming") && (d.delegator === user || id.roles.includes("admin"));
}
